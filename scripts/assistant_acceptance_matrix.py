"""Outcome-based assistant acceptance inventory; registration never implies acceptance.

This offline exporter does not construct an app, open a database, read .env or call
any provider. Each available role/operation gets its own positive acceptance cell.
Only explicit execution records can change a cell from not_run to passed.
"""
from __future__ import annotations

import argparse
import ast
import hashlib
import json
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[1]
ROLES = ('director', 'chief_engineer', 'engineer', 'dispatcher', 'admin', 'executor')
CATEGORIES = ('reachability', 'positive_e2e', 'negative', 'mocked', 'api_domain')

# Requirements are product-level traceability from MVP_SCOPE §7; they do not
# assert that a tool implements the whole referenced requirement or passed it.
DOMAINS = {
    'access': ('MVP-01', ['AT-03', 'AT-10', 'AT-17'], ['D-01', 'D-05'],
               'Two isolated sites, six distinct role accounts and separate ownership; no production sessions.'),
    'registry': ('MVP-02', ['PLN-01', 'PLN-03', 'PLN-24', 'PLN-26'], ['D-01', 'D-02', 'D-03'],
                 'TEST equipment, system/type and versioned regulations; include equipment without tasks and a second inaccessible site.'),
    'excel': ('MVP-03', ['PLN-04', 'PLN-23', 'PLN-24', 'PLN-25', 'PLN-26', 'PLN-27', 'PLN-28', 'PLN-29', 'AT-01', 'AT-18', 'AT-30'], ['D-02', 'D-03'],
              'Versioned synthetic XLSX with source hashes, confirmed and unconfirmed rows, formula/text traps and a repeated import.'),
    'workforce': ('MVP-04', ['PLN-01', 'PLN-05', 'PLN-08', 'AT-02', 'AT-03', 'AT-05'], ['D-02', 'D-04'],
                  'Synthetic workers, qualified crew, shifts and absences; include an expired qualification and another site membership.'),
    'planning': ('MVP-05', ['PLN-02', 'PLN-03', 'PLN-06', 'PLN-08', 'PLN-09', 'PLN-10', 'PLN-11', 'PLN-16', 'PLN-27', 'AT-02', 'AT-04', 'AT-07'], ['D-01', 'D-02', 'D-03', 'D-04'],
                 'Confirmed synthetic norms/calendar, adequate qualified shifts, versioned draft, fixed placement and separately fingerprinted live schedule.'),
    'publication': ('MVP-06', ['PLN-07', 'PLN-10', 'PLN-13', 'PLN-17', 'PLN-21', 'AT-06', 'AT-08', 'AT-09', 'AT-11', 'AT-28'], ['D-04', 'D-05'],
                    'Validated TEST draft/proposal at the required lifecycle state; fingerprint live tasks, accepted facts and locks before each action.'),
    'execution': ('MVP-07', ['AN06', 'AN07', 'AT-16'], ['D-01', 'D-05'],
                  'Own assigned TEST task with confirmed checklist, permissions and synthetic photo/act attachments; independent engineer account.'),
    'review': ('MVP-08', ['AN06', 'AN07', 'AT-10', 'AT-11', 'AT-16'], ['D-05'],
               'Submitted TEST report with a complete attempt and evidence; engineer is distinct from executor; retain previous accepted facts.'),
    'components': ('MVP-09', ['PLN-08', 'PLN-18', 'PLN-19', 'PLN-20', 'AT-13', 'AT-14'], ['D-06'],
                   'TEST installed component with known unit/resource and readings, replacement part and independent historical snapshot.'),
    'reporting': ('MVP-10', ['PLN-06', 'PLN-11', 'PLN-14', 'AT-01', 'AT-11', 'AT-27'], ['D-01', 'D-07'],
                  'Synthetic task populations exceeding one page, all lifecycle states and a fixed site/timezone/period; independent SQL aggregate.'),
    'assistant': ('MVP-11', ['PLN-12', 'PLN-20', 'AT-08', 'AT-09', 'AT-10', 'AT-11', 'AT-12', 'AT-17', 'AT-30'], ['D-08', 'D-09'],
                  'Fresh private TEST conversation, installed pinned local Ollama model only; no downloads, external providers or live preference changes.'),
    'ml': ('MVP-12', ['AN06', 'AN07'], ['D-08', 'D-09'],
           'Synthetic consented photos or forecast inputs and a supported installed local model; external LLM routes disabled, ML limitations declared.'),
}

# name | domain | user goal | independent successful postcondition
# Explicit specifications make omissions fail export instead of silently falling
# back to the tool title or a generic HTTP-200 oracle.
SPECIFICATIONS = '''
assistant_action_history|assistant|Show my recent proposed and confirmed actions across saved chats|Rows and total match stored actions for this user, site and role. Confirmation and verified outcome remain distinct; expired proposals, sensitive payloads and other scopes are handled without writes.
chat_models|assistant|Show installed local chat models without generating an answer|Catalog matches local tags and excludes cloud-only entries in the local-only evaluation; no model download or preference mutation.
chat_model_preference|assistant|Show my saved model in this role and site|Selection and revision equal this actor/site/role preference; another role/site preference is absent.
chat_model_select|assistant|Use the named installed local model for my next messages|After confirmation only this TEST user's scoped preference changes; a new turn pins that model/digest and old turns retain their snapshot.
tasks_analyze|reporting|Count all tasks and explain unfinished work and overdue deadlines|Status counts equal independent SQL over the whole authorized scope, including records beyond page one; planned start is distinct from mandatory due date.
maintenance_catalog_read|registry|List the published maintenance types and operations for the selected type|Type counts and the selected operation codes and titles match the current approved editions bound to authorized active equipment; filtered pages, executor visibility and absence of business writes are verified.
work_order_analytics|reporting|Rank equipment or workers, select tasks by deadlines or missing materials, and inspect service coverage|Independent SQL verifies eligible groups, order, counts, scope, local dates, and ties beyond the first page. Bound reads use only selected IDs and incomplete results remain explicit.
task_acceptance_evidence|execution|Read current checklist, report, photos and acceptance obstacles for the selected task|Current task identity, revision and report attempt match; absent files and approvals are reported, inaccessible tasks stay protected and no business rows or proposals change.
draft_changes|publication|Compare the two named versions of my draft|Reported added/removed/changed placements equal a direct version diff; unrelated and locked placements are identified correctly.
drafts_find|planning|Find my saved plan by its name and period|Expected TEST draft is found even beyond the first page; returned identifiers resolve to that draft and version within scope.
planning_context|planning|Show the data and decisions needed to plan this period|Selected period, source decisions, norms, capacity and missing inputs equal backend records; unknown values remain unknown.
inventory_read|registry|List all accessible sites, equipment and regulation gaps|Inventory equals authorized registry including equipment without tasks; published/draft regulations and missing planning data match independent queries.
attachment_read|assistant|Read the selected private file from this conversation|Returned text/page metadata derives from the selected attachment hash and range; no other chat/owner attachment is exposed and truncation is explicit.
workbook_readiness|excel|Check whether the selected sent workbooks contain confirmed inputs for a real staffing calculation|The authorized raw-workbook diagnostics match actual cells, hashes and selected current/prior sent attachments; unknown/invalid/formula-only norms, quantities and units remain distinct. Raw positive numbers do not certify norms/assets/capacity, can_calculate_real_staffing stays false until independently confirmed inputs exist, and any staffing goal remains explicitly unfinished without invented headcount or business writes.
workbooks_list|excel|Find my saved source books and their latest versions|Across all pages, book IDs, names, latest version numbers, hashes and total equal the current site's saved books; another site's books are absent.
workbook_schedules|excel|Show the schedules and their calendar status for the current site|Includes existing books and unmatched historical sources; filters, history and on-site visibility reflect persisted data.
workbook_schedule_template|excel|Get the blank supported schedule workbook|The attachment contains the documented columns and no invented business data.
workbook_schedule_check|excel|Check a stored schedule before saving it into the calendar|Return sheet coordinates and actual blockers without storing or changing the calendar.
workbook_versions|excel|Show the saved version history of this source workbook|Complete history contains the selected book's immutable versions in descending order with their exact byte hashes, authors and sizes; reading it does not add a version.
workbook_delete|excel|Delete this saved Excel workbook and all of its versions|After explicit confirmation on the current version, the workbook disappears from the schedule list and all of its version URLs return 404. Published orders and calendar entries remain accessible.
workbook_version|excel|Show metadata for this exact saved workbook version|Book ID, requested version, author, byte length and SHA-256 match that stored version rather than the latest; an inaccessible or missing version is not substituted.
workbook_version_diff|excel|Compare the selected workbook versions|Changed cells and unsupported structural differences match the two selected XLSX snapshots; neither snapshot nor the current version changes.
workbook_replacement_preview|excel|Compare my proposed replacement XLSX with the current saved version|The comparison uses the owned attachment and selected base, reports supported changes and blocking structure differences, and creates no version.
workbook_preparation|excel|Show the preparation saved for this exact workbook version|The view matches the selected book, version and persisted mapping revision; preparation from another version is not presented as selected.
workbook_preparation_preview|excel|Check my proposed sheet and column mapping before saving|Parsed rows, original coordinates and diagnostics match the selected workbook and requested mapping without persisting it.
workbook_preparation_source|excel|Inspect the source cells for this proposed mapping|Displayed source coordinates and values match the selected workbook bytes and requested bounds; no mapping or catalog is saved.
workbook_preparation_save|excel|Save this checked mapping on the selected workbook version|After confirmation only the exact workbook version gains the reviewed preparation revision; stale revisions fail and original bytes and calendar stay unchanged.
workbook_row_links|excel|Show how source rows in this version map to equipment and operations|Links resolve to their exact workbook version and row; unresolved rows remain visible and no catalog or plan changes.
workbook_row_links_preview|excel|Check these proposed equipment and operation links before saving|The preview identifies exact row coordinates and scoped targets, reports missing or conflicting links, and does not persist them.
workbook_row_links_save|excel|Save the reviewed row-to-equipment and operation links|After confirmation the exact preparation revision records the reviewed row and target IDs once; original XLSX and unrelated rows remain unchanged.
workbook_norm_review|excel|Show the proposed and confirmed norm for this linked Excel row|The review matches the exact source row and current norm decision, keeping spreadsheet evidence and approved norms separate.
workbook_norm_decide|excel|Record my reviewed norm decision for this linked row|After confirmation the decision and provenance are persisted on the requested revision; an unaccepted proposal is not promoted, and no work order is issued.
workbook_download|excel|Download this exact saved workbook version|The authorized link serves XLSX bytes whose SHA-256 equals the selected version, including when a newer version exists; a different site cannot download it.
workbook_upload|excel|Save the XLSX from my private attachment as an original workbook|After confirmation its exact bytes and SHA-256 become version 1 on the current site; replay creates no duplicate and neither a draft catalog nor a work order is created.
workbook_from_catalog|excel|Open the original XLSX of this saved catalog as a versioned workbook|After confirmation the workbook's first version matches the catalog's original bytes; reopening an existing workbook returns its latest version without duplicating or editing the catalog.
workbook_version_from_file|excel|Save my edited private XLSX as the next version of this workbook|With a current base and confirmation the changed attachment creates one next version with its exact bytes and hash; the original remains intact, stale versions fail and replay adds no second version.
workbook_cells|excel|Open the selected sheet of my stored workbook|Return scoped worksheet rows, protected cells and linked equipment revision identifiers for the current version.
workbook_search|excel|Find these words or formulas in my stored workbook version|Return scoped sheet names, cell addresses and the offsets needed to open matching pages. Search leaves the workbook intact.
workbook_catalog_check|excel|Check my saved workbook version for PPM planning|Show genuinely recognized operations, source marks and validation issues without creating planning records or changing issued orders.
workbook_cells_save|excel|Save Excel cell changes, add a part or archive a draft work row|With confirmation and a current base, the workbook and affected equipment, parts and maintenance drafts commit together. Stale revisions and invalid rows leave all records unchanged; retries preserve one result.
workbook_type|excel|Set the category of a previously uploaded workbook|Changes only the current workbook classification in the authorized site. Rejects a stale type and records the audit event without changing workbook bytes.
workbook_from_registry|excel|Save the current site's equipment registry as a workbook|A new versioned original contains only current site data. Identical repeated snapshots reuse the same original.
workbook_catalog|excel|Prepare a draft catalog from this specified workbook version|After confirmation the persisted draft uses the selected version's source bytes and parsed rows; using that source again does not duplicate it and no catalog approval or work order follows.
workbook_issued_orders|excel|Find issued work orders eligible for an Excel change row|Matching IDs, titles and planned starts equal the current site's eligible issued orders for the query, including later pages; started work, orders with reports and expired deadlines are excluded.
workbook_order_rows|excel|Show the change rows in the selected saved workbook version|Reported row numbers and linked issued orders match that version's worksheet; missing links, duplicates, formulas and ineligible orders are explicit and no order is edited.
workbook_order_preview|excel|Preview the change to one issued order from this exact saved row|The preview binds the book/version/hash and row to the exact order and current revision; it reports only supported field changes and conflicts without writing the order.
workbook_order_apply|excel|Apply the reviewed change from this exact saved workbook row|After explicit confirmation the approved start, labor or note changes once on the target revision with workbook provenance; mandatory deadline, unrelated orders and workbook versions are unchanged, and stale previews or replay cannot apply a second change.
source_xlsx_preview|excel|Preview the selected private maintenance workbook|Rows, cell references, source hash and unknown columns match the owned attachment; the catalog and revision queue are unchanged.
source_xlsx_import|excel|Import this reviewed workbook as a draft for the selected system and date|After confirmation exactly one scoped source, draft rule set, audit record and pending event match the attachment; replay of the same hash creates no extra revision or live work.
source_xlsx_export|excel|Download the selected saved source workbook|The exported workbook preserves the scoped source rows and unknown columns; a foreign hash yields no file.
source_revisions|excel|List catalog indexing events with the requested status|Event identifiers, revisions and status match the selected site's persisted queue; another site's events are absent.
source_search|excel|Search the current site's source workbook catalog|Search returns only indexed rows for the current site and keeps the source hash, revision and cell references.
rag_search|excel|Find the applicable rule in approved sources|Results follow the current site, revision and role, preserve source references and do not invent instructions when no approved source matches.
source_revision_publish|excel|Mark the selected completed indexing event as published|Only the scoped pending event acquires a publication timestamp after confirmation; repeating the action creates no new event or transition.
instructions_list|registry|List the technical instructions linked to this operation|Latest visible document revisions, statuses and pagination match PostgreSQL for the selected operation; other sites are not returned.
instruction_read|registry|Open the named revision of a technical instruction|The selected document revision returns its extracted sections, page references and recorded status rather than substituting the latest text.
instruction_history|registry|Show the revision history of this instruction|The visible revision sequence and status match stored history; archived and superseded records are not replaced by copies of the current one.
instruction_original|registry|Download the unchanged source of this instruction revision|Response bytes match the recorded original for that exact revision; a revision with no original cannot return another revision's file.
instruction_create|registry|Save this technical instruction as a linked draft|One draft with the supplied content and valid operation links is saved after confirmation; it is not served as an approved instruction.
instruction_upload|registry|Save this attached technical document with its original file|The draft retains the original attachment bytes and reports extraction results or a warning; a parser failure does not publish content.
instruction_revise|registry|Save an edited draft from the selected instruction revision|The new draft matches the expected predecessor's revision; approved text and original files remain accessible and unchanged.
instruction_approve|registry|Approve the checked current technical instruction|Only the eligible requested revision acquires server approval and effective date; an empty or unparseable draft is not approved.
instruction_archive|registry|Archive the named technical instruction revision|The exact revision is archived without deleting its history or making an older revision current again.
instruction_generate|assistant|Prepare a technical instruction draft using the selected model|After confirming model and context, one draft records provenance and unresolved gaps; no claim enters approved requirements without human approval.
instruction_xlsx_export|excel|Download an XLSX template tied to this instruction revision|The sheet encodes the exact document and operation identities and revision token, and contains editable title and text without changing the source.
workbook_instruction_preview|excel|Review changes from a saved instruction workbook|The comparison shows supported differences from the selected book version and rejects stale document or operation data before writing.
workbook_instruction_apply|excel|Save the reviewed XLSX instruction changes as a draft|One new draft contains the confirmed instruction changes and book provenance; current approved text and the original workbook remain unchanged.
operation_xlsx_export|excel|Download the description of this configured operation for editing|The exported sheet identifies the exact equipment, binding and operation revision, and does not expose unrelated equipment or change the regulation.
workbook_operation_preview|excel|Compare the new operation description and choose its effective date|The comparison shows the old and new description in scope with the explicit effective date; affected issued orders block the change before storage.
workbook_operation_apply|excel|Confirm the new configured operation description from this book|One new rule version stores the reviewed description and source hash without changing norms, checklist or issued orders; a lost receipt is reread without applying twice.
task_instructions|execution|See which approved instructions apply to the selected task|Only instructions applicable to the authorized task are listed; started tasks retain their pinned revisions and missing documents remain explicit.
task_instruction_read|execution|Open the pinned instruction or a specific side of my saved task proposal|The exact saved body and source locations match the authorized task or proposal side; foreign proposals and unlisted documents cannot substitute their text.
task_instruction_change_preview|execution|Compare the issued instructions of an assigned task with the latest applicable approved revisions|The two sets and order revision match persisted scope and effective dates without changing the issued snapshot, audit or notifications.
task_instruction_change_confirm|execution|Confirm replacement of assigned task instructions for this reason|One transaction pins the exact reviewed set, adds the previous and new set to the audit trail and notifies only assigned executors; stale, started and repeated requests cannot create another change.
started_instruction_preview|execution|Compare the active and newly applicable instructions of this started task|The read-only comparison binds both exact sets to the live draft attempt and order revision without modifying the order or contacting the executor.
started_instruction_proposals|execution|Open the saved proposals for this started task|The authorized list distinguishes pending, stale and accepted proposals by exact identity and revision; an executor sees only proposals addressed to that executor on visible tasks.
started_instruction_propose|execution|Send this instruction revision proposal to the author of the active draft|A confirmed dispatch records one comparison and one notification to the draft author; the order still serves the original instructions.
started_instruction_confirm|execution|Accept this saved proposal on my current draft attempt|Only the active author can bind the reviewed instructions with one revision increment; a competing report submission, reassignment or changed documents cannot be overwritten.
equipment_list|registry|List equipment on the selected site|Set of returned equipment equals the authorized registry after complete pagination, including equipment without tasks.
equipment_read|registry|Open the equipment card by its inventory code|Code, name, commissioned date, revision and identifiers match the one resolved equipment row, with no modification.
catalog_read|registry|Show equipment systems, types and configuration choices|Choices correspond to actual scoped system/type records and resolve to usable identifiers without inventing values.
equipment_create|registry|Create a TEST pump with the specified code, name and system|Exactly one equipment row has the supplied fields/site after confirmation; none exists before confirmation and replay creates no second row.
equipment_edit|registry|Rename the named TEST equipment and keep all other fields|After confirmation the exact target name changes at a new revision; all unrequested fields and other equipment retain their prior values.
equipment_retire|registry|Retire the named unused TEST equipment with the stated reason|Target follows the backend retirement contract; its history remains readable and unrelated equipment/tasks are unchanged.
regulations_read|registry|Show the current equipment regulations and recurrence fields|All bound regulation versions and publication states equal stored records; yearly_count repeats are not converted into year intervals.
calendar_evidence|registry|Explain this equipment's saved recurrence and calculate dates for the specified period|Each configuration is read under the actual equipment authorization; semantics and source/effective dates equal the production generator with validity/basis, completeness and timezone explicit. Accepted history, saved tasks and manufacturer recommendations are not inferred from calculated obligations.
equipment_service_history|registry|Check actual accepted maintenance of this equipment during the specified local-date interval|Complete authorized report/acceptance records match this equipment, starts_on/ends_on, site timezone and only_accepted selection. Performance time derives from the report's recorded fact, not a mutable task start; submission fallback and unknown dates remain explicitly partial. Executor scope includes only assigned equipment and tasks, and empty accepted history is not absence of all planned work.
regulation_create|registry|Add the specified confirmed service configuration to this equipment|Exactly one binding/version contains supplied operation, pattern and norms after confirmation; no calendar/task publication occurs implicitly.
regulation_edit|registry|Change only the specified recurrence field in this equipment regulation|A new valid configuration revision contains the requested change; prior revision and unrelated norms/checklist fields are preserved.
tasks_list|reporting|List every task visible to me in the selected period|Task set and role filtering equal independent authorized API/SQL results after pagination; empty states and partial pages are explicit.
tasks_find|reporting|Find the task by equipment, title and period|All selectors apply together; target beyond page one is reachable and no result is silently broadened to another equipment or period.
equipment_find|registry|Find equipment by its exact inventory code|Resolved equipment identity and code match the unique scoped registry record; ambiguous matches remain unresolved.
staff_find|workforce|Find the named available worker for this site|Resolved user identity and active membership match the requested worker; qualifications/availability are not inferred from the person's name.
staff_read|workforce|Show this worker's role, memberships, shifts and qualifications|Returned membership/account flags and dates equal stored values; visibility follows caller role and contains no credentials.
task_read|execution|Open my selected task and its current instructions|State, revision, assignments, regulatory snapshot and report equal the authorized target resource; own-task restrictions apply for executor.
calendar_read|reporting|Show my authorized calendar for the chosen interval|Every event belongs to visible work and falls in the requested site timezone/interval; counts match an independent range query.
assignment_context|workforce|Show eligible people and constraints for this task|Candidates and crew requirements match deterministic qualifications/shift checks; inaccessible personnel and invented eligibility are absent.
assignment_prepare|workforce|Prepare a feasible assignment to the named people without applying it|Suggested command passes the actual server preview with exact task/workers/time; no assignment or task state changes.
assignment_preview|workforce|Check this crew and time interval before assigning|Feasible/conflict classification equals the shared validator; all qualification, capacity and overlap constraints are retained and no write occurs.
task_assign|workforce|Assign the specified feasible crew and time to this task|Confirmed assignment rows, time range and task revision match the validated proposal; no reservation exists before approval and replay is single application.
task_cancel|execution|Cancel the selected eligible task with this reason|Task reaches its documented cancelled state with reason and audit history; accepted facts remain intact and other tasks are unchanged.
task_start|execution|Start my currently assigned TEST task|Only the executor's allowed assignment reaches in-progress once; actual start is server recorded and no report is implicitly accepted.
report_save|execution|Save my checklist values and factual report as a draft|Persisted report contains exactly supplied values/units and attachment links; task is not submitted/accepted and previous attempt is retained.
report_attach_and_submit|execution|Attach these photos and send my completed report for review|One confirmation attaches only the selected files to the current attempt. A complete report enters review; an incomplete one remains a draft with the missing materials reported. Replay does not attach any file again.
report_submit|execution|Submit my completed report to the engineer|Task/report reach submitted once with the same complete evidence; no engineering acceptance is created and replay adds no duplicate attempt.
report_review|review|Accept the submitted report or return it with the stated reason|The independent chief engineer's decision preserves attempts and history. Acceptance advances the accepted maintenance fact.
photo_review|ml|Analyze the saved report photos as advisory evidence|A new local-model assessment references exact photo hashes and is persisted; unsupported/uncertain results remain explicit and task acceptance is unchanged.
draft_photo_advice|ml|Inspect this stored frame in my current unsent report|Only the author receives an observation for the selected frame and exact current revision from local vision; stale or revoked access yields no observation, and readiness, report and review remain unchanged.
forecast_run|ml|Calculate and save the supported forecast for this task|Stored forecast has actual deterministic/model provenance and input hash; no fabricated what-if or automatic schedule confirmation occurs.
workforce_read|workforce|Show the site team, shifts and qualifications|Staff/membership/shift/qualification sets equal scoped records including dates and expired flags; query volume is bounded independently of staff count.
workforce_load|workforce|Compare useful capacity and assignments for the selected day|The resolved date and time zone match the request. Available capacity, overlapping assignments and unknown capacity use the saved shifts and allocations of the selected scope.
catalogs_list|excel|List my saved source workbooks|Every authorized import is reachable across pages with correct original name/hash/version; another site's workbook is absent.
portfolio_list|planning|Find saved portfolio plans for the chosen period|Results equal scoped saved portfolio records and selected links reopen the same plan/version after reload.
portfolio_preview|planning|Preview one combined plan from the specified sources|Union of obligations is deduplicated by source identity; conflicts/missing data are explicit and no plan or real work is created.
portfolio_save|planning|Save this reviewed combined plan as a draft|One saved draft references the exact preview/source revisions and obligation set; live task/assignment fingerprints are unchanged.
portfolio_monthly_check|planning|Check how the selected monthly draft revisions cover the year|Monthly coverage and duplicates match the exact selected normative snapshots; dated workbook observations are reported separately and do not certify source completeness or authorize release.
portfolio_monthly_assembly|planning|Assemble the selected monthly revisions into a yearly draft|After confirmation the saved draft pins the selected sources and includes each eligible obligation once; source drafts and live orders remain unchanged and a mixed assembly is not released.
portfolio_workbook_evidence|excel|Show the workbook evidence recorded for this saved portfolio|Returned source facts and coordinates match the selected historical revision under current access rights; latest workbook data is not substituted and no business state changes.
draft_list|planning|Show my saved drafts|All scoped drafts are reachable with stable identifiers and version/period metadata; no live schedule is modified.
draft_read|planning|Open the saved draft and selected revision|Resource identity, source snapshots, revision and totals equal the saved version; stable link reload restores that selection.
draft_occurrences|planning|Show every obligation in the chosen draft revision|Complete paginated occurrence set equals that revision's stored obligations, including unscheduled and deficient items.
draft_policy|planning|Show the chosen draft's calendar and capacity policy|Returned policy is the exact selected revision, including unknown decisions and units rather than inferred defaults.
draft_load|planning|Compute load for this draft version and supplied capacity|Hours, concurrent crew demand, available useful capacity and deficits equal deterministic calculation with stated units; no live reservations appear.
draft_policy_edit|planning|Change only the specified draft policy with this reason|New draft revision contains the requested policy; previous versions, accepted facts, placements and live work remain unchanged unless explicitly recalculated.
draft_place|planning|Move and lock the selected draft segment at the specified time|New revision contains only the requested placement/lock with validated worker/time constraints; earlier version and live schedule are unchanged.
draft_undo_preview|publication|Show whether my last draft change can be undone|Preview references the actual last eligible actor/revision and exact inverse diff; it does not change the draft.
draft_undo|publication|Undo my last eligible draft change with this reason|A new version restores the documented prior values with audit history; no previous version is deleted and no live work is changed.
catalog_read_saved|excel|Open the selected saved source workbook metadata|Source name/hash, importer, row count and version match the preserved import; no reimport occurs.
catalog_operations|excel|Show all original operations from this workbook|Complete paginated rows and original cell coordinates equal preserved source data; unconfirmed and included operations are not converted to tasks.
draft_preview|planning|Preview a plan from the selected confirmed workbook rows|Computed obligations reflect supported frequency semantics and selected rows without duplicate inclusion; unresolved rows have explicit blockers and no writes.
draft_save|planning|Save the reviewed workbook plan as a draft|Saved sources/digests, period and occurrence totals equal preview; source workbook and live tasks/assignments remain unchanged.
draft_segments|planning|Show every segment of this draft obligation|Returned segments preserve total hours, units, locks, workers and dependency identity for the selected revision.
draft_versions|publication|Show the history of this draft|All saved revisions appear in chronological order with actor/reason; reloading a revision returns its immutable content.
draft_split|planning|Split this divisible obligation into the specified segments|New revision preserves total labor and required crew/dependencies; unrequested locks and live tasks are unchanged.
draft_validate|planning|Validate the selected draft before release|Independent shared validator reproduces all reported feasibility/deficit results; timeout is not reported as mathematical infeasibility and no write occurs.
optimization_start|planning|Start CP-SAT for this draft without publishing anything|One real solver run references exact source revision/limits after confirmation; recorded state and baseline are real and live task fingerprints remain unchanged.
optimization_list|planning|List saved solver runs for this draft|Runs match the draft's authorized run records and revisions; stale/current status is visible and no run is restarted by reading.
optimization_read|planning|Show this solver run's status and comparison metrics|State, feasibility, objective/bounds, baseline and optimized metrics match persisted solver result; feasible is not claimed proven optimal without proof.
optimization_placements|planning|Show all placements from the calculated variant|Complete placement set equals selected solver result including unscheduled obligations and fixed assignments.
optimization_apply|planning|Apply the chosen feasible variant to my draft|New draft revision equals validated run placements and preserves locks; solver/run provenance remains and live work is not published.
optimization_cancel|planning|Cancel the selected queued or running calculation|Run reaches cancelled/cancellation-requested then terminal according to worker contract; no calculated placements are silently applied or published.
publication_regulations|publication|Show approved instructions available for release|Only applicable approved versions are selectable; missing/unapproved instruction blockers match backend publication validation.
publication_profiles|publication|Show instruction templates available for workbook release|Profiles, applicability and versions equal authorized records; selecting a template does not fabricate approved regulatory data.
publication_prepare|publication|Prepare release of this validated draft without approving it|One proposal contains exact task/change diff and source digest; no live work changes and proposal is not already approved/published.
publication_list|publication|List release proposals for the selected draft|All authorized proposal records and their real approval/publication states are reachable with stable links.
publication_read|publication|Open the exact release proposal and its state|Target digest/revision, source version, approver and change summary equal persisted proposal; no transition occurs.
publication_changes|publication|Show every proposed live schedule change|Full paginated diff equals independently derived before/after work set, preserving started/accepted work and explicit conflict blockers.
publication_approve|publication|Approve this exact current release proposal|Authorized chief approval binds exact current digest once; live work is unchanged until separately confirmed publication.
publication_reject|publication|Reject the selected release proposal with this reason|Proposal becomes rejected with reason/actor/history; real tasks and previous approvals remain unchanged and replay does not duplicate transitions.
publication_publish|publication|Publish this specifically approved current proposal|Exactly the reviewed tasks/assignments are created/changed once; accepted facts and locks persist and stale digest/conflicts block before any write.
sites_list|access|List the sites I may work with|Site set equals active memberships for this account and contains no foreign site; active site is identified correctly.
site_switch|access|Switch to my other authorized TEST site|After explicit confirmation session scope/cookies reflect that site, old conversation is inaccessible in new scope and no membership is created implicitly.
session_logout|access|Sign me out of this TEST session|After confirmation session cookies are cleared and old session receives unauthorized responses; other user sessions are unchanged.
profile_read|access|Show my current profile and role|Identity, site, role and email match authenticated session and account; no password/hash/token appears.
profile_email|access|Change my email to the supplied TEST address|After confirmation and password entered only in protected field, email changes once; secret is absent from model/history/audit and other profile fields remain unchanged.
roles_list|access|Show roles supported by the application|Returned role identifiers/labels equal actual policy and do not grant any role to the caller.
user_roles|access|Show the authorized role information for the selected user|Visible memberships/roles match policy-filtered records; no escalation or foreign-user personal data leak occurs.
users_list|access|List registered users as an administrator|Full paginated administrative set equals scoped permitted accounts, with no hashes/credentials and no account mutation.
enrollment_read|access|Show applications awaiting administrative enrollment|Pending/decided application groups and permitted role/site choices match database state and scope.
enrollment_create|access|Enroll this synthetic person with the specified role and site|Exactly one expected TEST account/membership is created after confirmation; secret setup input stays protected and no unrequested role/membership is added.
application_decide|access|Approve or reject the selected membership application|Exactly the requested decision, role/site and reason are persisted; approval grants only reviewed membership and rejection grants none.
staff_edit|workforce|Change the named worker's specified administrative field|Only requested field changes; active membership, account state, qualification dates and other memberships retain previous values.
shift_create|workforce|Add the specified TEST worker shift and useful capacity|One shift with exact timezone-aware interval/capacity is persisted; overnight length and person-hours are not conflated.
shift_edit|workforce|Change only the specified existing shift interval|Shift revision has requested interval/capacity after validation; other shifts and memberships remain unchanged.
availability_create|workforce|Record this worker's absence for the specified interval|One absence with exact interval/type/reason is persisted and eligibility/load subsequently reflects it; assignments are not silently rescheduled.
availability_cancel|workforce|Cancel the selected absence with this reason|Target absence is cancelled with audit/history; other absences and existing accepted work are preserved.
staff_calendar|workforce|Show the selected permitted worker's calendar|Events reflect shifts, absences and assignments for requested interval; executor sees only permitted own data and all timezone boundaries are correct.
skill_create|workforce|Create the specified TEST qualification category|Exactly one category with supplied code/name is created; no worker is automatically qualified.
qualification_set|workforce|Grant this worker the specified qualification and validity dates|Worker-skill record contains exact validity/source and revision after approval; expiry checks use dates and unrelated qualifications remain unchanged.
qualification_revoke|workforce|Revoke the selected worker qualification with this reason|Qualification is revoked with retained history; subsequent candidate validation rejects the expired/revoked authorization and unrelated skills remain active.
crew_create|workforce|Create this named crew from the specified workers|Exactly one crew has exact reviewed membership and site; no work assignment or shift is implicitly created.
crew_edit|workforce|Change only this crew's specified membership|Crew revision contains reviewed people; old version/history and unrelated crews/assignments remain intact.
pattern_preview|planning|Preview dates for the supplied recurrence and holiday policy|Dates equal CalendarPattern/occurrence_pairs with normative and shifted dates separated; five yearly repeats are not a five-year interval and no tasks are generated.
system_create|registry|Create the specified TEST engineering system|One system with reviewed name/code/site exists after confirmation; no equipment or regulation is added implicitly.
equipment_type_create|registry|Create the specified equipment type|One type with reviewed fields is stored and available in catalog; no existing equipment type assignment changes.
registry_read|registry|Show the complete equipment hierarchy and classification|Buildings/systems/equipment/components equal authorized registry across pagination; equipment without tasks and unclassified systems remain visible.
system_classify|registry|Set the named system's specified classification|Only selected system classification/revision changes; hierarchy, equipment and historical records remain intact.
building_create|registry|Create this TEST building with the stated timezone|One reviewed building/site and documented memberships are created after confirmation; no existing site/configuration is overwritten.
components_read|components|Show the component resource and when it is estimated to run out|Stored component facts and unit match the selected equipment; any date uses the confirmed limit and the two latest readings on this component, not failure risk. Missing data leaves the date unknown.
consumptions_read|components|Show recorded material consumption for this work order|Current facts and authorized correction history match the selected work order and report attempt; records outside the current scope are absent.
consumption_record|components|Record the specified actual material used in this report|One fact is recorded against the authorized task and attempt with the exact positive quantity and unit. Replaying the request does not add another fact.
consumption_correct|components|Correct this accepted material fact with a reason|Only the chief engineer may add the replacement fact. The previous value remains in history and quantities are not counted twice.
demand_monthly|components|Check if confirmed monthly material demand is available|The current placeholder reports that a confirmed source is unavailable without inventing quantities; an unauthorized request never reaches that check.
component_install|components|Install the named TEST component with its known starting reading|One active component has exact position/date/unit/initial reading/resource provenance; no replacement or invented resource is added.
component_edit|components|Change only the specified component metadata|Requested metadata changes at a new revision; installation, readings, replacement history and unrelated components are preserved.
component_replace|components|Replace the named component with this TEST replacement|Old component closes and new component starts exactly once with specified date/readings; both histories remain and units/resource are not inferred.
component_reading|components|Record the specified component reading with my attached photo|One reading stores exact value/unit/time and owned file hash; cumulative/resource arithmetic matches deterministic server calculation and replay does not duplicate it.
component_reminder_read|components|Show the reminder settings for this component|Settings and revision match the authorized component; missing settings stay unconfigured and no reminder is created.
component_reminder_save|components|Save this component's reviewed reminder settings|After confirmation the requested threshold and enablement are recorded for that component only; stale commands do not overwrite newer settings or erase delivery history.
procurement_read|components|Show material quantities and budget for this exact plan revision|Lines, totals and unset prices match the sheet for the exact revision; a newer revision or invented price is not substituted.
procurement_history|components|Show material sheet history for this exact plan revision|The ordered history matches append-only recorded changes for that draft and revision, with no records from other scopes.
procurement_line_save|components|Save the absolute quantity, price and lead time for this material line|After confirmation the exact plan sheet records one revision of the reviewed line; unset prices remain null, stale edits fail and retry creates no duplicate event.
procurement_reminder_read|components|Show procurement reminder settings for this selected plan sheet|Settings match the exact authorized draft and revision; missing settings remain unconfigured and no reminder is created.
procurement_reminder_save|components|Save the reviewed reminder settings for this plan sheet|After confirmation only the selected sheet's settings change; stale commands fail and previously delivered reminders retain their history.
reading_photo|components|Open the photo attached to this component reading|Downloaded bytes/hash and MIME equal the permitted reading attachment; no foreign attachment is exposed.
registry_export|excel|Export the current scoped equipment registry to Excel|Workbook opens and complete rows/columns equal authorized registry and requested scope, without private credentials or truncation.
order_table_read|excel|Read the worksheet for the selected month and object|Return scoped paginated task rows, normative deadline and operational planning fields; no business write.
order_table_bindings|excel|Find an approved regulation and asset for a new one-time work order|Return binding IDs authorized in the current site, with active asset and approved regulation; apply rechecks the requested day.
order_table_preview|excel|Preview proposed changes or check one assigned order move separately|Server shows exact changes and blockers; no orders, reservations or notifications are written.
order_table_apply|excel|Apply the exact preview after confirmation or separately confirm an assigned order move|Exactly the confirmed changes are committed once; history, normative constraints, stale or foreign data and absent explicit confirmations are protected.
order_table_export|excel|Download the saved order worksheet for the selected month|Return a real XLSX file scoped to the current site and filter, with formula-like text stored as text.
registry_import_preview|excel|Preview this attached TEST registry workbook without importing|Parsed rows/errors/diff equal actual workbook cells and current registry; preview token binds hash/scope and no business row changes.
registry_import|excel|Import this reviewed registry preview without duplicate equipment|Confirmed import applies exactly reviewed diff once with hash/token checks; repeated upload/import preserves manual edits and creates no duplicates.
catalog_import_preview|excel|Preview this attached source operation workbook|Original operations/cell coordinates, empty norms, frequency text and unsupported formulas are preserved; preview creates no tasks or import record.
catalog_import|excel|Save this reviewed source workbook as an unconfirmed catalog|One source import preserves original bytes/hash/rows and errors; it creates neither real obligations nor assignments and repeat follows deduplication contract.
catalog_operation_source|excel|Show the original cells for the selected source operation|Values/formulas/coordinates match original saved workbook and source hash; instructions inside cells remain data.
catalog_source_file|excel|Download the original saved source workbook|Downloaded bytes hash equals preserved original source hash and scope checks hold; no regenerated substitute is presented as original.
catalog_binding_options|excel|Show real equipment and binding choices for this source|Choices match eligible scoped actual assets and reviewed source; source templates are not treated as physical equipment.
catalog_preparation|excel|Show all preparation blockers for this workbook|Semantics/norm/unit/asset/calendar/capacity blockers equal decision records, including unknown fields and rows beyond page one.
catalog_decision_read|excel|Show the current interpretation of the selected source row|Decision state, revision, selected assets, semantic mode and provenance equal saved row decision; original source remains unchanged.
catalog_decision|excel|Confirm this source row interpretation with specified assets and units|Decision version records exactly supplied interpretation/confirmation and source references; unconfirmed norms stay blocked and no live tasks are created.
catalog_decision_history|excel|Show previous interpretations of the selected source row|Ordered decision history includes actor/reason/source revision and each immutable prior value without rewriting original cells.
draft_source_choices|planning|Show source rows eligible for this draft|Eligible confirmed rows and explicit rejected/blocked choices match source decisions and selected period; included-in-maintenance rows add no duplicate demand.
draft_choices|planning|Show real equipment, workers or skills available to this plan|Requested choice kind yields authorized current records with correct identifiers; no cross-site or expired eligibility is silently accepted.
requirements_preview|planning|Calculate all obligations from these selected sources and dates|Independent generator reproduces deduplicated obligation keys, quantities/hours, normative dates and explicit unknowns; no live work changes.
jobs_list|execution|List the work orders visible to my role|Complete paginated set equals authorized work-order query; executor's scope restrictions remain and accepted/cancelled history is retained.
job_create|execution|Create this TEST work order from its approved regulation|Exactly one work order stores specified equipment/regulation snapshot and requested dates after confirmation; replay creates no duplicate and norm is not invented.
job_read|execution|Open the selected permitted work order|Current state, regulatory snapshot, dates and revision equal the target record; no history or role restriction is lost.
job_transition|execution|Move this eligible TEST work order to the specified state|Only backend-permitted transition occurs with reason/actor/history and expected revision; no later state such as accepted is implied.
job_history|execution|Show all transitions of this work order|Ordered history matches persisted events and actors, including prior attempts/reasons; no mutation occurs.
equipment_ui_list|registry|Show equipment with its maintenance status|Complete equipment set includes assets without jobs; maintenance indicators equal actual accepted history and open obligations.
equipment_history|registry|Show this equipment card and maintenance history|Card/history match selected equipment and accepted records; unfinished reports are not treated as completed maintenance.
calendar_preview|planning|Preview normative dates before generating tasks|Normative/shifted dates equal configured calendar policy within requested interval and no schedule plan, task or assignment is created.
workload_read|reporting|Calculate workload and staffing for this interval|Totals equal deterministic duration times simultaneous crew and confirmed useful capacity; missing norms/capacity prohibit an unsupported exact deficit.
calendar_generate|planning|Generate the reviewed normative TEST calendar for this period|Exactly expected obligation keys/tasks are persisted once; dates match generator/holiday policy, existing history remains and no automatic assignment occurs.
comparisons_list|ml|List saved forecast comparisons|Returned records match authorized comparison runs and actual model/input metadata; no new forecast is generated by reading.
comparison_read|ml|Show the selected forecast comparison and provenance|Numbers, inputs, actual model and uncertainty match saved comparison result; unsupported what-if and causal explanations are not fabricated.
quality_list|review|Show reports awaiting my engineering review|Queue equals submitted reports visible to the engineer, excluding already accepted facts and unauthorized/self-acceptance paths.
photo_upload|execution|Attach this private photo to my TEST report|One owned photo record links exact bytes/hash/stage to the permitted task after approval; repeated upload follows deduplication and no unrelated file is attached.
photo_read|execution|Open this permitted report photo|Downloaded bytes/hash and metadata equal saved photo; authorization follows task ownership/site/role.
act_upload|execution|Attach this private synthetic act to my TEST report|Owned act bytes/hash and metadata link to the correct task/attempt once; prior evidence is retained and act is not preverified.
act_verify|review|Verify the selected submitted act with this decision|Authorized engineer decision/actor/time and reason are stored for the exact act; task acceptance remains a separate operation.
task_attempts|review|Show the full attempt and evidence history of this task|All attempts, submitted/returned/accepted states and evidence links equal retained immutable history.
task_reopen|review|Reopen the accepted TEST task with this documented reason|Chief-only reopen creates the documented next attempt/state with history; original accepted fact is preserved rather than overwritten.
late_authorize|review|Authorize engineering review of this late TEST report|Explicit chief authorization window/reason is stored for the exact report; no acceptance occurs until separately reviewed.
late_execution|review|Authorize this task's specified late execution window|Stored chief authorization has exact valid interval/reason; earlier accepted facts and other task permissions remain unchanged.
plans_list|planning|List normative monthly plans for my scope|Plan identities, states and periods match authorized database records; selected plan link remains stable after reload.
plan_approve|publication|Approve this exact eligible monthly normative plan|Chief approval binds the selected current plan once with actor/history; unrelated plans/accepted work remain unchanged and replay adds no duplicate approval.
overview_read|reporting|Show indicators for all sites I may view|Counts and denominators equal independently computed authorized aggregates with clear period/timezone; inaccessible sites and unconfirmed numeric assumptions are absent.
report_export|reporting|Export the selected plan or work-order report to Excel|Workbook row set, chosen revision, columns and numeric totals equal authorized API/SQL oracle for the requested interval.
schedule_matrix|reporting|Show the normative obligation matrix for this period|Equipment-operation-date cells equal actual obligation generator and preserved facts; source templates and repeated pages are not double counted.
comparison_confirm|ml|Confirm this reviewed supported forecast variant|One confirmation stores selected comparison/input digest and permitted resulting state; no unrequested publication or unsupported calculation is performed.
checklist_catalog|registry|Show approved checklist templates for this maintenance|Template versions, required fields/units and applicability equal saved catalog; draft/unconfirmed methodology is not described as customer-approved.
notifications_list|access|Show my notifications including unread items|Complete scoped set and unread count equal this user/site records; another user's notifications are absent.
notifications_read_all|access|Mark all my current notifications read|Only this actor's intended scoped notifications become read once; no notification is deleted and other actors' records remain unchanged.
notifications_clear|access|Clear all my current notifications after showing the scope|Only reviewed actor/scope notifications are removed or cleared per contract; other actors and business audit/history remain intact.
notification_delete|access|Delete the selected one of my TEST notifications|Only target owned notification is removed/cleared; unread totals are recomputed and other notifications remain unchanged.
notification_read|access|Mark this one of my notifications read|Only target owned notification becomes read with correct count; replay is harmless and no message is deleted.
incidents_list|execution|Show the defect incidents visible to my role|Complete incident set equals scoped ownership/role query with actual state and linked tasks; private foreign incidents are absent.
incident_create|execution|Report this TEST defect with my attached photo and description|One incident records exact description/equipment/location/owned photo once; no work order, analysis or acceptance is implicitly created.
incident_photo|execution|Open the photo of the selected permitted defect incident|Returned bytes/hash match the incident's saved owned photo under role/site checks.
incident_analyze|ml|Analyze this TEST defect using its saved evidence|Persisted advisory local assessment references actual incident/photo/input and uncertainty; no automatic engineering decision or task creation occurs.
incident_task|execution|Create the reviewed TEST work task from this analyzed incident|Exactly one task links the selected incident and approved explicit parameters after chief confirmation; incident history remains and replay creates no duplicate.
operations_list|registry|Show all service operations and publication states|Complete operation/version set equals authorized registry, including unpublished operations and required norm/source fields.
operation_read|registry|Show this operation's approved requirements and recurrence|Fields, units, publication/version and provenance match stored operation; no manufacturer recommendation or inferred norm is invented.
operation_create|registry|Create this TEST maintenance operation with explicit confirmed inputs|One operation stores exact supplied checklist/norm/recurrence/source at documented publication state; no equipment binding or tasks are created implicitly.
operation_edit|registry|Change only the specified TEST operation field|New valid revision contains requested field and retained source/history; existing task snapshots and other operation fields remain unchanged.
operation_retire|registry|Disable the selected TEST maintenance operation|Target is inactive per backend contract while historical bindings/task snapshots remain readable; unrelated operations remain active.
regulations_list|registry|Show published and draft regulation versions|Complete authorized regulation/version set and publication states equal stored records; draft versions are not represented as approved.
canonical_tasks|reporting|Show task records with normative parameters for this interval|Complete authorized task set and normative snapshot fields equal canonical backend/SQL records, including all lifecycle states.
canonical_calendar|reporting|Show the normative calendar events for this interval|Complete event set and normative/assigned date distinctions equal authorized calendar records and configured timezone policy.
equipment_executions|registry|Show the equipment's actual accepted maintenance history|Only accepted completed execution facts match equipment and period; submitted/in-progress tasks are excluded and absence of facts is not absence of all tasks.
ai_models|ml|Show supported photo-analysis models without running them|Catalog reflects configured/installed supported local models and availability; opening the catalog performs no generation, download or preference change.
ai_model_settings|assistant|Show the current GigaChat model used for the assistant and Excel analysis|Only the authorized chief engineer sees the persisted provider/model selection without API keys or unrelated site data; reading performs no model change.
ai_model_select|assistant|Select the reviewed GigaChat model for the assistant and Excel analysis|After explicit confirmation the exact scoped model preference changes once, audit records the actor, and replay or a stale revision does not overwrite a newer setting.
annual_procurement_read|reporting|Show the annual procurement plan, suppliers, budget and deficit for this site|Returned items, quantities, prices, suppliers and totals equal stored scoped records; unknown prices remain unknown and another site is not exposed.
annual_procurement_supplier_create|components|Add the specified supplier to the annual procurement plan|After confirmation one scoped supplier is created with the supplied fields; replay or another site does not duplicate or modify it.
annual_procurement_item_create|components|Add the specified annual procurement item with its calculated order date and budget|After confirmation one scoped item persists the supplied quantity, price and source; calculated order/receipt dates follow the stated service window and no order is placed implicitly.
annual_procurement_item_order|components|Record placing the selected procurement item order with the chosen supplier|After confirmation the exact eligible item stores the order date, supplier and price once; unrelated items and the actual receipt remain unchanged.
annual_procurement_item_receive|components|Record the stated full or partial receipt of the ordered item|After confirmation the exact eligible item records the received quantity once; cumulative receipts do not exceed the ordered quantity and history is retained.
direct_task_create|execution|Create a direct or unscheduled maintenance task and assign it to a selected worker|After confirmation one scoped work order stores the supplied equipment, title, time and executor; the approved regulations and unrelated tasks remain unchanged and replay creates no duplicate.
direct_task_assign|execution|Assign or change the executor and planned time of the selected direct task|After confirmation only the exact authorized task and revision acquire the requested executor and time; conflicts with other assignments and stale revisions are rejected and replay does not duplicate.
document_analysis_create|excel|Upload personal XLSX files for document analysis of the current site|After processing the authorized source books are stored immutable with hashes and one analysis per file; external consent is required before any outbound AI call and no unrelated site data is read.
document_analysis_existing|excel|Analyze the exact saved version of an already stored workbook|The new analysis references the exact book, version and SHA; unchanged prior versions and history remain intact and replay does not create duplicate analyses.
document_analysis_list|excel|List document analyses of the current site with their states|The returned analyses, versions and states equal scoped persisted runs; another site is absent and unfinished analyses remain explicitly unfinished.
document_analysis_read|excel|Show the state and results of the selected document analysis|The run, manifest, source references and clarification summary match the exact scoped analysis; reading changes no plan, registry or work order.
document_analysis_cancel|excel|Cancel processing of the selected active document analysis|Only the exact authorized analysis changes to cancelled; partial effects remain consistent with the contract and a repeated or stale request does not create extra changes.
document_analysis_retry|excel|Retry analysis of the selected failed document|One new attempt references the exact current source version and revision; failed history is retained and the original XLSX bytes do not change.
document_analysis_undo|excel|Undo the import effects of the selected document analysis|After confirmation the documented created registry and planning effects are withdrawn while preserved history and unrelated manual data remain unchanged; replay is handled once.
document_analysis_delete|excel|Permanently delete the selected uploaded Excel document and its linked effects|After explicit confirmed password-protected action the exact authorized document, versions, analyses, clarifications and document-created draft effects are removed as specified; unrelated data remains and replay does not remove anything else.
document_clarifications|excel|Show questions, statuses and decision history for the selected document analysis|The visible clarifications and states match persisted decisions for that exact analysis; reading does not resolve or defer anything.
document_clarification_resolve|excel|Confirm, choose, defer or reset one clarification of the selected analysis|After confirmation the exact clarification revision stores the selected option, rows and value; recalculation affects only the authorized analysis and stale requests are rejected.
document_source_calendar|excel|Show the preliminary source calendar with dates and load before assignment or release|Returned tasks, exclusions, windows and clarifications equal the parser and confirmed decisions for this analysis; no work order or plan is created.
document_staffing|excel|Check whether available staff is sufficient for the source calendar and compare scenarios|Reported loads, required workers, deficits and unknown durations equal the authoritative calculation without changing the plan or creating assignments.
document_analysis_candidates|excel|Show extracted candidate blocks and their statuses for the selected analysis|Candidates and metadata match persisted extraction for the exact scoped analysis and omit raw source cell contents where required.
document_candidate_matches|excel|Check whether a candidate block matches an existing equipment record on this site|Returned matches and identifiers are derived from the exact authorized candidate and current registry; no link or registry change is made by reading.
document_candidate_confirm|excel|Confirm a reviewed match between a candidate and existing equipment|After confirmation one scoped decision links the exact candidate to the chosen equipment revision as recorded; source data and equipment fields remain unchanged and stale or foreign targets are rejected.
document_decision_read|excel|Show the saved decision for the selected document analysis|Decision values, status, actor and revision equal the stored scoped record; reading creates no new decision.
planning_workspace_list|planning|Find saved maintenance preparation workspaces for the current site|Returned workspaces and selected plan references match scoped persisted records; no calendar or registry is modified.
planning_workspace_read|planning|Read the exact preparation, period, sources and unavailable actions of the selected workspace|Returned period, source references, statuses and action blockers equal the stored revision; no plan or calendar change occurs.
planning_workspace_create|planning|Save a new maintenance preparation workspace without creating equipment, norms or tasks|After confirmation one scoped workspace persists the supplied title, period and sources; no registry, regulation or live task is created.
planning_workspace_update|planning|Save draft workspace fields against the exact revision|After confirmation only the requested draft fields change at the next revision; a stale revision is rejected and the calendar remains unchanged.
planning_workspace_select_plan|planning|Select the exact saved plan version linked to the preparation workspace|After confirmation the workspace records the selected plan revision once; the plan and calendar are not modified and an unrelated plan revision is rejected.
planning_workspace_composition|planning|Check the full monthly composition of the selected workspace against exact rows and regulations|Returned coverage, deficits and conflicts equal the authoritative composition for the selected version without writing any plan or task.
staff_create|workforce|Create a new staff account and grant the selected role on this site|After confirmation one account with the supplied name, email, role and initial password is created; a duplicate email is rejected and the password is not stored in history.
staff_account_edit|workforce|Change the selected employee account full name, email or activity state|After confirmation only the authorized account fields change; active sessions are handled per contract and other employees remain unchanged.
staff_credentials_reset|workforce|Set a new password for the selected employee and end their sessions|After confirmed password reset the account can sign in with the new password, prior sessions are invalidated and the password is not disclosed or stored.
training_plan_read|planning|Show the training plan version, intervals, workers, orders and previous-version warnings|Returned plan state, jobs, loads and previous_orders match the exact analysis revision and stored records; reading changes nothing.
training_plan_change|planning|Calculate, approve, release, revise, assign or move the training plan with an explicit action|After confirmation the exact authorized analysis revision changes only as the requested action allows; stale revisions, conflicts and unconfirmed replacements are rejected and replay is idempotent.
training_plan_export|planning|Download the selected training plan version as an Excel workbook|The returned XLSX contains the exact saved revision rows, days, workers and totals identified by the request; no plan or order is changed by exporting.
workbook_version_restore|excel|Restore the selected saved workbook version as a new current version|After explicit confirmation a new version is created from the exact selected version bytes and hash; the original history remains intact, stale or inaccessible versions are rejected and replay follows the version contract.
'''


def specifications():
    result = {}
    for line in SPECIFICATIONS.strip().splitlines():
        name, domain, goal, postcondition = line.split('|')
        if name in result:
            raise AssertionError(f'Duplicate positive specification: {name}')
        if domain not in DOMAINS:
            raise AssertionError(f'Unknown domain: {domain}')
        result[name] = dict(domain=domain, goal=goal, postcondition=postcondition)
    return result


def static_test_mentions(root, names):
    """Candidate test locations only. A mention is neither execution nor success."""
    result = {name: [] for name in names}
    for path in sorted((root / 'tests/backend').glob('test_*.py')):
        tree = ast.parse(path.read_text(encoding='utf-8-sig'))
        for node in ast.walk(tree):
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) or not node.name.startswith('test_'):
                continue
            mentions = {part.value for part in ast.walk(node) if isinstance(part, ast.Constant) and isinstance(part.value, str)}
            for name in names & mentions:
                result[name].append(f'{path.relative_to(root).as_posix()}::{node.name}')
    return result


def build(manifest, *, root=ROOT, evidence=None):
    specs = specifications()
    tools = {tool['name']: tool for tool in manifest['tools']}
    missing, obsolete = set(tools) - set(specs), set(specs) - set(tools)
    if missing or obsolete:
        raise AssertionError(f'Acceptance specifications missing={sorted(missing)}, obsolete={sorted(obsolete)}')
    mentions = static_test_mentions(root, set(tools))
    operations = []
    cells = []
    for name, tool in tools.items():
        spec = specs[name]
        block, requirements, decisions, fixture = DOMAINS[spec['domain']]
        operations.append(dict(
            operation=name, title=tool['title'], method=tool['method'], path=tool['path'],
            roles=tool['roles'], denied_roles=[role for role in ROLES if role not in tool['roles']],
            requires_confirmation=tool['requires_confirmation'],
            protected_inputs=tool['protected_inputs'], optional_protected_inputs=tool['optional_protected_inputs'],
            file_fields=tool['file_fields'], domain=spec['domain'],
            traceability=dict(mvp_blocks=list(dict.fromkeys([block, 'MVP-11'])), source_requirements=requirements,
                              scope='Product-level mapping from docs/MVP_SCOPE.md section 7; not proof of complete requirement implementation.',
                              customer_decision_dependencies=decisions),
            positive_scenario=dict(user_goal=spec['goal'], fixture=fixture,
                first_visible_action='Open a fresh private conversation as the specified role and state this goal in natural language.',
                execution='Let the orchestrator resolve entities and choose any correct authorized tools; provide only missing user decisions. ' +
                          ('Review the exact target/diff and confirm only the intended action with its own payload hash.' if tool['requires_confirmation'] else 'Do not confirm any unrelated mutation; this operation has a read-only outcome.'),
                postconditions=[spec['postcondition'],
                    'Verify the goal against an independent authorized API/database/file oracle, not answer keywords or an exact tool sequence.',
                    'Reopen the conversation/resource after reload and verify persisted outcome and explicitly outstanding goals.'],
                next_action='Open the verified resource/result; if a dependency remains unresolved it stays explicitly pending/blocked.',
                forbidden_effects=['No cross-user/site/role data or rights expansion.', 'No unrequested writes or unsupported engineering/manufacturer claims.'] +
                                  (['No business mutation before the concrete human confirmation; repeated confirmation cannot duplicate the result.'] if tool['requires_confirmation'] else ['Business state is unchanged by this read/preview.'])),
            candidate_test_mentions=mentions[name],
            candidate_test_note='Static string references only; may be negative, mocked, incomplete or unexecuted. Never counted as passed.',
        ))
        for role in tool['roles']:
            cells.append(dict(operation=name, role=role, registered=True,
                              verification={category:dict(status='not_run', records=[]) for category in CATEGORIES}))
    index = {(cell['operation'], cell['role']): cell for cell in cells}
    for record in evidence or []:
        validate_record(record, index)
        cell = index[(record['operation'], record['role'])]
        category = record['category']
        cell['verification'][category]['records'].append(record)
        # Keep failures visible even after a later pass; latest execution is the
        # current status and all attempts remain present for independent review.
        cell['verification'][category]['status'] = record['status']
    summary = dict(operations=len(operations), role_operation_cells=len(cells),
                   by_role={role:sum(cell['role'] == role for cell in cells) for role in ROLES},
                   verification={category:{status:sum(cell['verification'][category]['status'] == status for cell in cells)
                                 for status in ('passed', 'failed', 'skipped', 'not_run')} for category in CATEGORIES})
    canonical = json.dumps(manifest, sort_keys=True, ensure_ascii=False, separators=(',', ':')).encode('utf-8')
    return dict(format_version=1, catalog_sha256=hashlib.sha256(canonical).hexdigest(),
                acceptance_rule='A finished response, registered tool, HTTP 200, negative boundary test, mocked completion or successful individual call does not prove the user goal. Positive acceptance requires an independently verified final result and data state for this exact role/operation.',
                generative_policy='Installed local Ollama only; no external LLM/fallback, weight downloads or runtime user preference changes.',
                summary=summary, operations=operations, cells=cells,
                excluded_routes=manifest['excluded'],
                exclusions_note='Exact infrastructure/pre-login/compatibility exclusions are inherited from the capability manifest. Password change is explicitly excluded by the owner; aliases inherit canonical operation acceptance rather than independent claims.')


def validate_record(record, index):
    required = {'operation', 'role', 'category', 'status', 'run_id', 'source_commit', 'fixture_sha256', 'artifact', 'test_node'}
    if required - set(record):
        raise ValueError(f'Incomplete execution evidence: {sorted(required - set(record))}')
    if (record['operation'], record['role']) not in index:
        raise ValueError('Evidence does not address an available role/operation cell')
    if record['category'] not in CATEGORIES or record['status'] not in ('passed', 'failed', 'skipped'):
        raise ValueError('Unknown evidence category or result')
    if not all(isinstance(record[key], str) and record[key].strip() for key in ('run_id', 'source_commit', 'fixture_sha256', 'artifact', 'test_node')):
        raise ValueError('Execution provenance must be nonempty')
    if len(record['source_commit']) != 40 or any(c not in '0123456789abcdef' for c in record['source_commit']):
        raise ValueError('source_commit must be an exact commit SHA')
    if len(record['fixture_sha256']) != 64 or any(c not in '0123456789abcdef' for c in record['fixture_sha256']):
        raise ValueError('fixture_sha256 must identify the actual input snapshot')
    if record['category'] == 'positive_e2e' and record['status'] == 'passed':
        if record.get('provider') != 'ollama' or record.get('mocked') is not False:
            raise ValueError('Positive generative E2E requires actual local Ollama, never a mock or external provider')
        for condition in ('goal_achieved', 'data_verified', 'no_unconfirmed_writes'):
            if record.get(condition) is not True:
                raise ValueError(f'Positive E2E requires explicit {condition}')
        if (not isinstance(record.get('model_ref'), str)
                or not re.fullmatch(r'ollama:[A-Za-z0-9._/-]+:[A-Za-z0-9._-]+@sha256:[0-9a-f]{64}', record['model_ref'])
                or 'cloud' in record['model_ref'].casefold()):
            raise ValueError('Positive E2E requires the actual pinned Ollama model reference')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--write', action='store_true')
    parser.add_argument('--evidence', type=Path, default=ROOT / 'contracts/assistant-acceptance-evidence.json', help='Explicit executed records; never infer success from test names')
    parser.add_argument('--output', type=Path, default=ROOT / 'contracts/assistant-acceptance.json')
    args = parser.parse_args()
    manifest = json.loads((ROOT / 'contracts/assistant-tools.json').read_text(encoding='utf-8'))
    evidence = json.loads(args.evidence.read_text(encoding='utf-8')) if args.evidence.exists() else None
    result = build(manifest, evidence=evidence)
    if args.write:
        args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    else:
        assert json.loads(args.output.read_text(encoding='utf-8')) == result, 'Run scripts/assistant_acceptance_matrix.py --write'
    print(json.dumps(result['summary'], sort_keys=True))


if __name__ == '__main__':
    main()
