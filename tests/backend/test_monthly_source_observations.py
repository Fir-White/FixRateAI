"""Annual reconciliation exposes only calendar months of frozen Excel observations."""
from contextlib import closing
import json
from uuid import uuid4

from sqlalchemy import text

from tests.backend.test_monthly_draft_check import _check, _db_state, _member
from tests.backend.test_portfolio_plans import PATH, save_portfolio
from tests.backend.test_publication_workbook_freshness import evidence_draft
from tests.backend.test_management import managed
from tests.backend.test_runtime_integration import login, runtime
from tests.backend.test_workbooks import workbook_site


def test_observation_months_are_distinct_from_normative_counts_and_live_books(workbook_site):
    engine, app, _, login_local, ids = workbook_site
    chief, plan, _, book_version, _ = evidence_draft(workbook_site)
    with engine.connect() as conn:
        source = conn.scalar(text("""SELECT source_snapshot FROM planning_draft_versions
            WHERE site_id=:site AND draft_id=:draft AND revision=:rev"""),
            dict(site=ids["site"], draft=plan["draft_id"], rev=plan["revision"]))
    original = source["input"]
    annual_input = dict(original, requirements=dict(original["requirements"], starts_on="2027-01-01", ends_on="2027-12-31"))
    annual_input.pop("workbook_evidence")
    annual, _, _ = save_portfolio(chief, annual_input)
    alternative, _, _ = save_portfolio(chief, original)
    url = f"{PATH}/{annual['draft_id']}/monthly-check"
    selected, other = _member(plan, plan["revision"]), _member(alternative)

    def summary(*refs):
        return _check(chief, url, 1, *refs)["source_observations"]

    def expect(months, undated=0, outside=0, invalid=0):
        return dict(year=2027, months=months, undated_facts=undated,
                    outside_year_facts=outside, invalid_versions=invalid)

    before = _db_state(engine, ids["site"])
    report = _check(chief, url, 1, selected, other)
    assert report["source_observations"] == expect(["2027-02"])
    assert report["issue_counts"]["DUPLICATE_OCCURRENCE"] == 1
    assert report["release_readiness"] == "not_checked"
    assert summary(other, selected) == report["source_observations"]
    assert _db_state(engine, ids["site"]) == before

    def frozen_variant(**fact):
        changed = dict(source, workbook_evidence=[dict(source["workbook_evidence"][0], **fact)])
        with engine.begin() as conn:
            conn.execute(text("""UPDATE planning_draft_versions SET source_snapshot=CAST(:data AS jsonb)
                WHERE site_id=:site AND draft_id=:draft AND revision=1"""),
                dict(site=ids["site"], draft=other["draft_id"], data=json.dumps(changed)))

    # Frozen observation dates can differ from the enclosing plan month and window.
    frozen_variant(observed_on="2027-01-31")
    assert summary(selected, other) == expect(["2027-01", "2027-02"])
    frozen_variant(observed_on=None)
    assert summary(selected, other) == expect(["2027-02"], undated=1)
    frozen_variant(observed_on="2026-12-31")
    assert summary(selected, other) == expect(["2027-02"], outside=1)
    frozen_variant(normative_source_date="2027-01-31")
    assert summary(selected, other) == expect(["2027-02"], invalid=1)
    # Removing a live book does not rewrite provenance already frozen in the exact plan.
    deleted = chief.delete(book_version.split("/versions/")[0], params={"expected_version": 1})
    assert deleted.status_code == 204, deleted.text
    assert summary(selected) == expect(["2027-02"])
    director = uuid4()
    email = f"{director}@example.test"
    with engine.begin() as conn:
        conn.execute(text("""INSERT INTO users(user_id,full_name,email,password_hash)
            SELECT :director,'TEST ONLY source observations reader',:email,password_hash FROM users WHERE user_id=:user"""),
            dict(ids, director=director, email=email))
        conn.execute(text("INSERT INTO site_memberships(site_id,user_id,role) VALUES (:site,:director,'director')"),
                     dict(ids, director=director))
    with closing(login_local(email)) as reader:
        assert _check(reader, url, 1, selected)["source_observations"] == expect(["2027-02"])
        evidence = f"{PATH}/{selected['draft_id']}/workbook-evidence"
        assert reader.get(evidence, params={"revision":selected["revision"]}).status_code == 403
    with closing(login(app, "director")) as foreign:
        assert foreign.get(url, params={"annual_revision":1,"months":[f"{selected['draft_id']}:{selected['revision']}"]}).status_code == 404
