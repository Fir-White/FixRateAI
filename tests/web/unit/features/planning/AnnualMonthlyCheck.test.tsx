import {act,render,screen,waitFor,within} from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import {Link,MemoryRouter,useLocation,useNavigate} from 'react-router-dom';
import {beforeEach,expect,it,vi} from 'vitest';
import AnnualMonthlyCheck from '@/features/planning/AnnualMonthlyCheck';
import {draftPlansApi,type DraftOverview,type DraftRecord} from '@/shared/api/draftPlans';
import {portfolioPlansApi as api,type MonthlyCheckReport,type MonthlyVersion} from '@/shared/api/portfolioPlans';
import {ApiQueryProvider} from '@/shared/lib/ApiQueryProvider';
import {invalidateApiQueries} from '@/shared/lib/apiQueryCache';

const annualId='00000000-0000-4000-8000-000000000001', monthId='00000000-0000-4000-8000-000000000002';
const annual={draft_id:annualId,revision:1,import_id:null,source_kind:'portfolio',title:'Годовой состав',
  starts_on:'2027-01-01',ends_on:'2027-12-31',parent_revision:null,created_at:'2026-12-08T00:00:00Z',
  created_by:'chief',author_name:'Инженер',reason:'Учебный план',input_sha256:'a'.repeat(64),occurrence_count:1,
  segment_count:1,total_person_hours:'1',status:'draft',ready_for_real_plan:false} satisfies DraftRecord;
const month={...annual,draft_id:monthId,title:'Январские работы',ends_on:'2027-01-31'} satisfies MonthlyVersion;
const open=`/planning?mode=requirements&portfolio=${annualId}&portfolio_revision=1&monthly_annual=${annualId}:1&monthly_open=1`;
const selected=`${open}&monthly_revision=${monthId}:1`;
const valid:MonthlyCheckReport={annual,months:[month],consistent:true,release_readiness:'not_checked',
  expected_occurrences:1,accounted_once:1,total_issues:0,issue_counts:{},issues:[]};

function LocationWitness() {
  const {search}=useLocation();
  const navigate=useNavigate();
  return <><output aria-label="Текущая вкладка">{new URLSearchParams(search).get('mode')}</output>
    <button onClick={()=>navigate(-1)}>Назад в браузере</button></>;
}
function mount(path:string) {
  render(<MemoryRouter initialEntries={[path]}><ApiQueryProvider scope="synthetic-site">
    <Link to={path.replace('mode=requirements','mode=catalog')}>Другая вкладка</Link><LocationWitness/>
    <AnnualMonthlyCheck record={annual} timezone="Asia/Yekaterinburg"/>
  </ApiQueryProvider></MemoryRouter>);
}

beforeEach(()=>vi.restoreAllMocks());

it('keeps focus and offers Previous if a loaded page becomes empty',async()=>{
  let resolvePage!:(data:{items:MonthlyVersion[];total:number})=>void;
  const pending=new Promise<{items:MonthlyVersion[];total:number}>(resolve=>{resolvePage=resolve;});
  vi.spyOn(api,'monthlyVersions').mockResolvedValueOnce({items:[month],total:26})
    .mockReturnValueOnce(pending).mockResolvedValue({items:[month],total:25});
  const user=userEvent.setup();
  mount(open);
  const next=await screen.findByRole('button',{name:'Следующая'});
  next.focus();await user.keyboard('{Enter}');
  expect(next).toHaveFocus();
  await act(async()=>resolvePage({items:[],total:25}));
  expect(await screen.findByText(/На этой странице больше нет версий/)).toBeVisible();
  expect(next).toHaveFocus();
  const previous=screen.getByRole('button',{name:'Предыдущая'});
  act(()=>invalidateApiQueries());
  previous.focus();await user.keyboard('{Enter}');
  expect(await screen.findByRole('button',{name:/Январские работы, версия 1/})).toBeVisible();
  expect(previous).toHaveFocus();
});

it('does not present a stale response overtaken by a data write',async()=>{
  let resolveOld!:(data:MonthlyCheckReport)=>void;
  const first=new Promise<MonthlyCheckReport>(resolve=>{resolveOld=resolve;});
  vi.spyOn(api,'monthlyVersions').mockResolvedValue({items:[month],total:1});
  const check=vi.spyOn(api,'monthlyCheck').mockReturnValueOnce(first).mockRejectedValueOnce(new Error('Выберите неопубликованные месячные версии'));
  mount(selected+'&monthly_report=1');
  await waitFor(()=>expect(check).toHaveBeenCalledTimes(1));
  act(()=>invalidateApiQueries());
  await act(async()=>resolveOld(valid));
  expect(await screen.findByRole('alert')).toHaveTextContent('Выберите неопубликованные месячные версии');
  expect(screen.queryByText('Сохранённые версии согласуются')).not.toBeInTheDocument();
  expect(check).toHaveBeenCalledTimes(2);
});

it('allows a read-only viewer to see a compatible report without a save action',async()=>{
  vi.spyOn(api,'monthlyVersions').mockResolvedValue({items:[month],total:1});
  vi.spyOn(api,'monthlyCheck').mockResolvedValue(valid);
  mount(selected+'&monthly_report=1');
  expect(await screen.findByText('Сохранённые версии согласуются')).toBeVisible();
  expect(screen.queryByRole('button',{name:'Сохранить годовой черновик'})).not.toBeInTheDocument();
});

it('distinguishes dated observations in exact selected versions from normative coverage',async()=>{
  vi.spyOn(api,'monthlyVersions').mockResolvedValue({items:[month],total:1});
  const withObservations={...valid,source_observations:{year:2027,months:['2027-01'],
    undated_facts:1,outside_year_facts:1,invalid_versions:1}};
  vi.spyOn(api,'monthlyCheck').mockResolvedValue(withObservations);
  mount(selected+'&monthly_report=1');
  const section=await screen.findByRole('region',{name:'Исходные отметки Excel'});
  expect(within(section).getByText(/1 из 12 месяцев/)).toBeVisible();
  expect(within(section).getByText(/Полнота исходников не подтверждена/)).toBeVisible();
  expect(within(section).getByText(/Сводка неполная/)).toBeVisible();
  expect(screen.getByText(/Учтено ровно по одному разу: 1 из 1/)).toBeVisible();
  expect(screen.queryByRole('button',{name:'Сохранить годовой черновик'})).not.toBeInTheDocument();
});

it.each([false,true])('ignores a delayed version lookup across history navigation (with Back: %s)',async(back)=>{
  let resolveDraft!:(data:DraftOverview)=>void;
  const pending=new Promise<DraftOverview>(resolve=>{resolveDraft=resolve;});
  vi.spyOn(api,'monthlyVersions').mockResolvedValue({items:[],total:0});
  const lookup=vi.spyOn(draftPlansApi,'overview').mockReturnValue(pending);
  const user=userEvent.setup();
  mount(selected);
  await user.click(await screen.findByRole('button',{name:/Открыть черновик/}));
  expect(lookup).toHaveBeenCalledWith(monthId,1);
  await user.click(screen.getByRole('link',{name:'Другая вкладка'}));
  if(back)await user.click(screen.getByRole('button',{name:'Назад в браузере'}));
  await act(async()=>resolveDraft({record:month} as DraftOverview));
  expect(screen.getByLabelText('Текущая вкладка')).toHaveTextContent(back?'requirements':'catalog');
  if(back)expect(screen.getByRole('button',{name:/Открыть черновик/})).toBeEnabled();
});
