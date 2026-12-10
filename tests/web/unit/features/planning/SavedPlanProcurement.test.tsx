import {render,screen} from '@testing-library/react';
import {beforeEach,expect,it,vi} from 'vitest';
import {MemoryRouter} from 'react-router-dom';
import {SavedPlan} from '@/features/planning/CatalogPlans';
import {draftPlansApi,type DraftRecord} from '@/shared/api/draftPlans';
import type {CatalogWorkspace} from '@/features/equipment/CatalogImports';

const session=vi.hoisted(()=>({role:'chief_engineer'}));
vi.mock('@/shared/session/SessionContext',()=>({useSession:()=>({profile:{role:session.role}})}));
vi.mock('@/features/planning/PlanLoadPanel',()=>({default:()=> <h3>Нагрузка выбранной версии</h3>}));
const record:DraftRecord={draft_id:'draft-exact',revision:7,title:'Выбранный план',starts_on:'2028-02-01',ends_on:'2028-02-29',
  author_name:'Инженер',occurrence_count:1,total_person_hours:'1.5',parent_revision:6,import_id:null,source_kind:'portfolio',
  created_at:'2028-01-01T00:00:00Z',created_by:'chief',reason:'Синтетическая проверка перехода',input_sha256:'a'.repeat(64),
  segment_count:1,status:'draft',ready_for_real_plan:false};
const workspace:CatalogWorkspace={catalogId:'',stage:'plan',draftId:'draft-exact',draftRevision:7,planView:'load',selectPlanView:vi.fn(),
  selectDraft:vi.fn(),selectCatalog:vi.fn(),selectStage:vi.fn()};
beforeEach(()=>{
  vi.restoreAllMocks();session.role='chief_engineer';
  vi.spyOn(draftPlansApi,'overview').mockResolvedValue({record,months:[],validation:{
    validator_version:'test',status:'incomplete',checked_at:'2028-01-01T00:00:00Z',
    input_sha256:'a'.repeat(64),resource_sha256:'b'.repeat(64),total_issues:0,issue_counts:{},issues:[],
    total_person_hours:'1.5',placed_person_hours:'0',unplaced_segments:1,days:[],ready_for_real_plan:false,
  }});
  vi.spyOn(draftPlansApi,'occurrences').mockResolvedValue({items:[],total:0});
});
it.each(['chief_engineer','director'])('opens demand for the exact displayed revision for %s without creating a plan',async role=>{
  session.role=role;
  const create=vi.spyOn(draftPlansApi,'create');
  render(<MemoryRouter><SavedPlan record={record} timezone="UTC" mayEdit={false} mayApprove={false}
    onPickVersion={()=>{}} onSaved={()=>{}} workspace={workspace}/></MemoryRouter>);
  expect(await screen.findByRole('link',{name:'Открыть потребность по этой версии'}))
    .toHaveAttribute('href','/procurement?section=demand&draft=draft-exact&plan_revision=7');
  expect(screen.queryByText('Расчёт закупок для версии графика пока недоступен.')).not.toBeInTheDocument();
  expect(create).not.toHaveBeenCalled();
});
it.each(['engineer','admin','dispatcher','executor'])('does not expose the procurement route to %s',async role=>{
  session.role=role;
  render(<MemoryRouter><SavedPlan record={record} timezone="UTC" mayEdit={false} mayApprove={false}
    onPickVersion={()=>{}} onSaved={()=>{}} workspace={workspace}/></MemoryRouter>);
  await screen.findByRole('heading',{name:'Нагрузка выбранной версии'});
  expect(screen.queryByRole('link',{name:'Открыть потребность по этой версии'})).not.toBeInTheDocument();
});
