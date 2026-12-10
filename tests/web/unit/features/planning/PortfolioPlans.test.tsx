import { beforeEach,expect,it,vi } from 'vitest';
import { act,fireEvent,render,screen,waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { PortfolioPlans,SavePortfolio } from '@/features/planning/PortfolioPlans';
import { portfolioPlansApi as api,type PortfolioPreview } from '@/shared/api/portfolioPlans';
import type { RequirementsRequest } from '@/shared/api/requirements';
import {draftPlansApi as drafts,type DraftRecord,type PlanValidation} from '@/shared/api/draftPlans';
import {ApiError} from '@/shared/api/request';
import {ApiQueryProvider} from '@/shared/lib/ApiQueryProvider';
import {invalidateApiQueries} from '@/shared/lib/apiQueryCache';
import {newPolicy} from '@/features/planning/PolicyFields';
import {MemoryRouter} from 'react-router-dom';

const requirements:RequirementsRequest={starts_on:'2027-01-01',ends_on:'2027-12-31',include_regulations:true,catalog:null};
const preview:PortfolioPreview={input_sha256:'a'.repeat(64),generator_version:'portfolio-occurrences-v1',total_occurrences:2,total_segments:2,total_person_hours:'5',selected_rows:1,unselected_rows:216,can_save:true,total_issues:0,issues:[],items:[],ready_for_real_plan:false,excluded_occurrences:3,requirements_sha256:'b'.repeat(64)};
const record:DraftRecord={draft_id:'portfolio',revision:1,parent_revision:null,import_id:null,source_kind:'portfolio',title:'Общий план ТО',starts_on:requirements.starts_on,ends_on:requirements.ends_on,created_at:'2026-11-14T00:00:00Z',created_by:'chief',author_name:'Инженер',reason:'Проверенный состав',input_sha256:'a'.repeat(64),occurrence_count:2,segment_count:2,total_person_hours:'5',status:'draft',ready_for_real_plan:false};
beforeEach(()=>{vi.restoreAllMocks();vi.spyOn(api,'preview').mockResolvedValue(preview);vi.spyOn(api,'create').mockResolvedValue(record);});

it('saves the full reviewed scope only after an explicit check and a reason',async()=>{
  const user=userEvent.setup(),saved=vi.fn();render(<SavePortfolio requirements={requirements} timezone="UTC" onSaved={saved}/>);
  expect(api.preview).not.toHaveBeenCalled();expect(api.create).not.toHaveBeenCalled();
  await user.click(screen.getByRole('button',{name:'Проверить общий черновик'}));
  expect(await screen.findByText(/Уже выдано или принято: 3/)).toBeVisible();
  expect(screen.getByRole('button',{name:'Сохранить общий план'})).toBeDisabled();
  await user.type(screen.getByLabelText('Основание общего плана'),'Проверенный состав');
  await user.click(screen.getByRole('button',{name:'Сохранить общий план'}));
  await waitFor(()=>expect(saved).toHaveBeenCalledWith(record));
  expect(api.create).toHaveBeenCalledWith(expect.objectContaining({kind:'portfolio',requirements,policy:expect.objectContaining({capacity_status:'unknown',capacity_hours_per_24h:null,access_status:'unknown'})}),'a'.repeat(64),expect.any(String),'Общий план ТО','Проверенный состав');
});

it('keeps the entered fields and retry key after a failed save',async()=>{
  vi.mocked(api.create).mockRejectedValueOnce(new ApiError(409,'Состав изменился — повторите проверку'));
  const user=userEvent.setup();render(<SavePortfolio requirements={requirements} timezone="UTC" onSaved={vi.fn()}/>);
  await user.click(screen.getByRole('button',{name:'Проверить общий черновик'}));
  await user.type(await screen.findByLabelText('Основание общего плана'),'Согласованный период');
  await user.click(screen.getByRole('button',{name:'Сохранить общий план'}));
  expect(await screen.findByRole('alert')).toHaveTextContent('Состав изменился');
  expect(screen.getByLabelText('Основание общего плана')).toHaveValue('Согласованный период');
  await user.click(screen.getByRole('button',{name:'Сохранить общий план'}));
  expect(vi.mocked(api.create).mock.calls[1][2]).toBe(vi.mocked(api.create).mock.calls[0][2]);
});

it('keeps a reviewed unknown or overlapping source blocked',async()=>{
  vi.mocked(api.preview).mockResolvedValue({...preview,can_save:false,total_issues:1,issues:[{code:'REQUIREMENTS_REVIEW',message:'Проверьте одинаковые работы из двух источников',row_number:null,occurrence_id:null,segment_id:null,date:null}]});
  const user=userEvent.setup();render(<SavePortfolio requirements={requirements} timezone="UTC" onSaved={vi.fn()}/>);
  await user.click(screen.getByRole('button',{name:'Проверить общий черновик'}));
  expect(await screen.findByText('Проверьте одинаковые работы из двух источников')).toBeVisible();
  await user.type(screen.getByLabelText('Основание общего плана'),'Причина');
  expect(screen.getByRole('button',{name:'Сохранить общий план'})).toBeDisabled();expect(api.create).not.toHaveBeenCalled();
});

it('creates a portfolio with explicitly chosen shift minutes and invalidates preview on invalid raw edits',async()=>{
  const user=userEvent.setup();render(<SavePortfolio requirements={requirements} timezone="UTC" onSaved={vi.fn()}/>);
  await user.click(screen.getByText('Условия расчёта: полезное время и доступ'));
  await user.selectOptions(screen.getByLabelText('Способ учёта ёмкости'),'shift');
  expect(screen.getByLabelText('Учётный фонд на смену, мин')).toHaveValue('');
  expect(screen.getByRole('button',{name:'Проверить общий черновик'})).toBeDisabled();
  await user.type(screen.getByLabelText('Учётный фонд на смену, мин'),'600');
  await user.type(screen.getByLabelText('Плановый фонд на смену, мин'),'450');
  await user.click(screen.getByRole('checkbox',{name:'Учитывать все известные интервалы занятости, включая завершённые'}));
  await user.click(screen.getByRole('button',{name:'Проверить общий черновик'}));
  await user.type(await screen.findByLabelText('Основание общего плана'),'TEST ONLY retained portfolio reason');
  expect(api.preview).toHaveBeenLastCalledWith(expect.objectContaining({policy:expect.objectContaining({
    capacity_hours_per_24h:null,capacity_confirmed:false,
    shift_budget:{format_version:1,accounted_minutes:600,planned_minutes:450,booking_charge_rule:'all_known_intervals'}})}));
  fireEvent.change(screen.getByLabelText('Плановый фонд на смену, мин'),{target:{value:'450.5'}});
  expect(screen.queryByRole('button',{name:'Сохранить общий план'})).not.toBeInTheDocument();
  expect(screen.getByRole('button',{name:'Проверить общий черновик'})).toBeDisabled();
  expect(api.create).not.toHaveBeenCalled();
  fireEvent.change(screen.getByLabelText('Плановый фонд на смену, мин'),{target:{value:'450'}});
  await user.click(screen.getByRole('button',{name:'Проверить общий черновик'}));
  expect(await screen.findByLabelText('Основание общего плана')).toHaveValue('TEST ONLY retained portfolio reason');
  await user.click(screen.getByRole('button',{name:'Сохранить общий план'}));
  await waitFor(()=>expect(api.create).toHaveBeenCalledTimes(1));
  expect(vi.mocked(api.create).mock.calls[0][0].policy.shift_budget?.planned_minutes).toBe(450);
});

it('freezes an uncertain portfolio save and reuses the exact original command',async()=>{
  vi.mocked(api.create).mockRejectedValueOnce(new ApiError(408,'TEST ONLY uncertain portfolio'));
  const user=userEvent.setup();render(<SavePortfolio requirements={requirements} timezone="UTC" onSaved={vi.fn()}/>);
  await user.click(screen.getByRole('button',{name:'Проверить общий черновик'}));
  await user.type(await screen.findByLabelText('Основание общего плана'),'TEST ONLY exact portfolio');
  await user.click(screen.getByRole('button',{name:'Сохранить общий план'}));
  expect(await screen.findByRole('alert')).toHaveTextContent('TEST ONLY uncertain portfolio');
  expect(screen.getByLabelText('Основание общего плана')).toBeDisabled();
  await user.click(screen.getByRole('button',{name:'Повторить ту же попытку сохранения'}));
  await waitFor(()=>expect(api.create).toHaveBeenCalledTimes(2));
  expect(vi.mocked(api.create).mock.calls[1]).toEqual(vi.mocked(api.create).mock.calls[0]);
});

it('retains the exact policy attempt when reading the linked portfolio head fails',async()=>{
  const selected={...record,ends_on:'2027-01-02'};
  const validation:PlanValidation={validator_version:'TEST',status:'incomplete',checked_at:record.created_at,
    input_sha256:'a',resource_sha256:'b',total_issues:0,issue_counts:{},issues:[],
    total_person_hours:'5',placed_person_hours:'0',unplaced_segments:2,days:[],ready_for_real_plan:false};
  vi.spyOn(api,'list').mockResolvedValue({items:[selected],total:1});
  vi.spyOn(drafts,'versions').mockResolvedValue({items:[selected],total:1});
  vi.spyOn(drafts,'overview').mockResolvedValue({record:selected,months:[],validation});
  vi.spyOn(drafts,'occurrences').mockResolvedValue({items:[],total:0});
  vi.spyOn(drafts,'policy').mockResolvedValue({record:selected,policy:newPolicy()});
  vi.spyOn(drafts,'changePolicy').mockRejectedValueOnce(new ApiError(408,'TEST ONLY uncertain linked policy'))
    .mockResolvedValue({...selected,revision:2});
  const user=userEvent.setup();
  render(<ApiQueryProvider scope="TEST linked portfolio"><PortfolioPlans timezone="UTC" mayEdit workspace={{
    catalogId:'',stage:'plan',draftId:selected.draft_id,draftRevision:1,planView:'work',
    selectCatalog:vi.fn(),selectStage:vi.fn(),selectDraft:vi.fn(),selectPlanView:vi.fn(),
  }}/></ApiQueryProvider>);
  await user.click(await screen.findByRole('button',{name:'Изменить условия расчёта'}));
  await user.type(screen.getByLabelText('Причина изменения условий'),'TEST ONLY survive head refresh');
  await user.click(screen.getByRole('button',{name:'Сохранить условия новой версией'}));
  await screen.findByRole('button',{name:'Повторить ту же попытку сохранения'});
  vi.mocked(drafts.versions).mockRejectedValueOnce(new ApiError(503,'TEST ONLY head refresh unavailable'));
  act(()=>{invalidateApiQueries();window.dispatchEvent(new Event('focus'));});
  await screen.findByText('TEST ONLY head refresh unavailable');
  expect(screen.getByLabelText('Причина изменения условий')).toHaveValue('TEST ONLY survive head refresh');
  expect(screen.getByLabelText('Причина изменения условий')).toBeDisabled();
  await user.click(screen.getByRole('button',{name:'Повторить ту же попытку сохранения'}));
  await waitFor(()=>expect(drafts.changePolicy).toHaveBeenCalledTimes(2));
  expect(vi.mocked(drafts.changePolicy).mock.calls[1]).toEqual(vi.mocked(drafts.changePolicy).mock.calls[0]);
  expect(screen.getByRole('button',{name:'Сохранить условия новой версией'})).toBeDisabled();
  expect(screen.getByText(/Актуальность версии не подтверждена/)).toBeVisible();
});

it('does not allow annual assembly through a retained head whose freshness is unknown',async()=>{
  const annual={...record,draft_id:'00000000-0000-4000-8000-000000000101'};
  const month={...annual,draft_id:'00000000-0000-4000-8000-000000000102',ends_on:'2027-01-31'};
  const validation:PlanValidation={validator_version:'TEST',status:'incomplete',checked_at:record.created_at,
    input_sha256:'a',resource_sha256:'b',total_issues:0,issue_counts:{},issues:[],
    total_person_hours:'5',placed_person_hours:'0',unplaced_segments:2,days:[],ready_for_real_plan:false};
  vi.spyOn(api,'list').mockResolvedValue({items:[annual],total:1});
  vi.spyOn(drafts,'versions').mockResolvedValue({items:[annual],total:1});
  vi.spyOn(drafts,'overview').mockResolvedValue({record:annual,months:[],validation});
  vi.spyOn(drafts,'occurrences').mockResolvedValue({items:[],total:0});
  vi.spyOn(drafts,'policy').mockResolvedValue({record:annual,policy:newPolicy()});
  vi.spyOn(api,'monthlyVersions').mockResolvedValue({items:[month],total:1});
  vi.spyOn(api,'monthlyCheck').mockResolvedValue({annual,months:[month],consistent:true,release_readiness:'not_checked',
    expected_occurrences:2,accounted_once:2,total_issues:0,issue_counts:{},issues:[]});
  vi.spyOn(api,'assemble').mockResolvedValue(annual);
  const url=`/planning?mode=requirements&portfolio=${annual.draft_id}&portfolio_revision=1&monthly_annual=${annual.draft_id}:1&monthly_open=1&monthly_revision=${month.draft_id}:1&monthly_report=1`;
  const user=userEvent.setup();
  render(<MemoryRouter initialEntries={[url]}><ApiQueryProvider scope="TEST annual freshness"><PortfolioPlans timezone="UTC" mayEdit workspace={{
    catalogId:'',stage:'plan',draftId:annual.draft_id,draftRevision:1,planView:'work',
    selectCatalog:vi.fn(),selectStage:vi.fn(),selectDraft:vi.fn(),selectPlanView:vi.fn(),
  }}/></ApiQueryProvider></MemoryRouter>);
  await user.type(await screen.findByLabelText('Основание сборки'),'TEST ONLY do not write under a stale head');
  vi.mocked(drafts.versions).mockRejectedValueOnce(new ApiError(503,'TEST ONLY annual head unavailable'));
  act(()=>{invalidateApiQueries();window.dispatchEvent(new Event('focus'));});
  await screen.findByText('TEST ONLY annual head unavailable');
  await screen.findByText('Сохранённые версии согласуются');
  const save=screen.queryByRole('button',{name:'Сохранить годовой черновик'});
  if(save)await user.click(save);
  expect(api.assemble).not.toHaveBeenCalled();
});
