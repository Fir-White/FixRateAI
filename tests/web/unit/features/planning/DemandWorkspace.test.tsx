import {afterEach,expect,it,vi} from 'vitest';
import {fireEvent,render,screen,waitFor} from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import {MemoryRouter} from 'react-router-dom';
import {DemandWorkspace} from '@/features/planning/DemandWorkspace';
import {procurementApi,type DemandLine,type DemandPage} from '@/shared/api/procurement';
import {draftPlansApi,type DraftOverview} from '@/shared/api/draftPlans';
import {registryApi} from '@/shared/api/registry';
import type {InstalledComponent} from '@/shared/types/registry';
import {ApiError} from '@/shared/api/request';

afterEach(()=>{vi.restoreAllMocks();sessionStorage.clear();});
const plan={draft_id:'draft',revision:1,title:'Тестовый месячный план',starts_on:'2027-04-01',ends_on:'2027-04-30',import_id:null};
const line:DemandLine={source:{kind:'component',component_id:'part'},item_code:'A',modification:'',unit:'шт',name:'Фильтр',
  quantity:'2.000',quantity_basis:'Проверено инженером',needed_on:'2027-04-15',unit_price:'100.00',price_basis:'Тестовая прошлая закупка',price_on:'2026-12-09',
  lead_time_months:1,purchase_day:{day:1,month_end_rule:'clip'},active:true,source_key:'a'.repeat(64),line_version_id:'line',line_revision:1,
  sheet_revision:1,equipment_id:'equipment',recorded_by:'actor',recorded_at:'2026-12-10T00:00:00Z',purchase_on:'2027-03-01',currency:'RUB',
  source_snapshot:{equipment:{asset_code:'PUMP',name:'Насос'},component:{name:'Фильтр',revision:1,current_usage:'1600.000',usage_unit:'hour',resource_basis:'Паспорт',normative_replacement:{due_on:null,reason:'insufficient_readings'}}}};
const totals={line_count:3,missing_price_count:2,undated_count:1,known_subtotal:'500.00',total_amount:null,currency:'RUB' as const};
const page:DemandPage={view:'lines',sheet:{sheet_id:'sheet',site_id:'site',draft_id:'draft',plan_revision:1,revision:1},
  plan_title:plan.title,starts_on:plan.starts_on,ends_on:plan.ends_on,items:[line],total:1,offset:0,limit:25,totals,horizon_totals:totals};
function setup() {
  vi.spyOn(procurementApi,'plans').mockResolvedValue({items:[plan],total:1});
  vi.spyOn(draftPlansApi,'versions').mockResolvedValue({items:[],total:0});
  vi.spyOn(draftPlansApi,'overview').mockResolvedValue({record:plan,months:[],validation:{}} as unknown as DraftOverview);
  vi.spyOn(draftPlansApi,'occurrences').mockResolvedValue({items:[],total:0});
  vi.spyOn(procurementApi,'equipment').mockResolvedValue({items:[],total:0});
  vi.spyOn(procurementApi,'optional').mockResolvedValue(page);
}
const view=(role:'chief_engineer'|'director'='chief_engineer')=>render(<MemoryRouter initialEntries={['/procurement?draft=draft&plan_revision=1']}>
  <DemandWorkspace role={role} scope={`user:site:${role}`}/></MemoryRouter>);

it('shows the exact saved plan, incomplete full budget and real history without mutation controls for director',async()=>{
  setup();vi.spyOn(procurementApi,'history').mockResolvedValue({sheet:page.sheet,items:[line],total:1});
  view('director');
  expect(await screen.findByRole('heading',{name:'Тестовый месячный план · версия 1'})).toBeVisible();
  expect(screen.getByText('500,00 ₽',{exact:false})).toBeVisible();
  expect(screen.getByText(/Полный бюджет неизвестен/)).toBeVisible();
  expect(screen.queryByRole('button',{name:'Подтвердить потребность'})).not.toBeInTheDocument();
  await userEvent.click(screen.getByRole('button',{name:'История A'}));
  const history=await screen.findByRole('region',{name:'История потребности'});
  expect(history).toHaveTextContent('Тестовая прошлая закупка');
  expect(screen.queryByText('actor',{exact:true})).not.toBeInTheDocument();
});

it('selects a real component source and retains the editor while the sheet is refetched',async()=>{
  setup();
  vi.mocked(procurementApi.equipment).mockResolvedValue({items:[{equipment_id:'equipment',asset_code:'PUMP',name:'Насос'}] as never,total:1});
  vi.spyOn(registryApi,'components').mockResolvedValue([{component_id:'part',equipment_id:'equipment',position_code:'filter',name:'Фильтр',removed_on:null}] as InstalledComponent[]);
  vi.mocked(procurementApi.optional).mockResolvedValue(null);
  view();
  await screen.findByRole('heading',{name:'Тестовый месячный план · версия 1'});
  await userEvent.selectOptions(await screen.findByLabelText('Вид источника'),'component');
  await userEvent.click(await screen.findByRole('button',{name:'PUMP · Насос'}));
  await userEvent.click(await screen.findByRole('button',{name:'Выбрать Фильтр · filter'}));
  fireEvent.change(screen.getByLabelText('Код номенклатуры'),{target:{value:'A'}});
  fireEvent.change(screen.getByLabelText('Количество'),{target:{value:'2.0001'}});
  await userEvent.click(screen.getByRole('button',{name:'Обновить ведомость'}));
  await waitFor(()=>expect(procurementApi.optional).toHaveBeenCalledTimes(2));
  expect(screen.getByLabelText('Количество')).toHaveValue('2.0001');
  expect(screen.getByText('PUMP · Насос / filter · Фильтр')).toBeVisible();
});
it('cannot erase an uncertain attempt through a previously opened replacement prompt',async()=>{
  setup();
  vi.mocked(procurementApi.equipment).mockResolvedValue({items:[{equipment_id:'equipment',asset_code:'PUMP',name:'Насос'}] as never,total:1});
  vi.spyOn(registryApi,'components').mockResolvedValue([{component_id:'part',equipment_id:'equipment',position_code:'filter',name:'Фильтр',removed_on:null}] as InstalledComponent[]);
  vi.mocked(procurementApi.optional).mockResolvedValue(null);
  vi.spyOn(procurementApi,'save').mockRejectedValue(new ApiError(408,'TESTONLY ambiguous'));
  view();
  await screen.findByRole('heading',{name:'Тестовый месячный план · версия 1'});
  await userEvent.selectOptions(screen.getByLabelText('Вид источника'),'component');
  await userEvent.click(await screen.findByRole('button',{name:'PUMP · Насос'}));
  await userEvent.click(await screen.findByRole('button',{name:'Выбрать Фильтр · filter'}));
  for(const [label,value] of [['Код номенклатуры','A'],['Наименование','Фильтр'],['Единица количества','шт'],['Количество','2'],['Основание количества','Тестовое основание']])
    fireEvent.change(screen.getByLabelText(label,{exact:true}),{target:{value}});
  await userEvent.click(screen.getByRole('button',{name:'Новая потребность'}));
  expect(screen.getByRole('button',{name:'Заменить ввод'})).toBeEnabled();
  fireEvent.click(screen.getByLabelText('Подтверждаю источник, количество и сохранение ведомости без изменения ППР'));
  await userEvent.click(screen.getByRole('button',{name:'Подтвердить потребность'}));
  expect(await screen.findByRole('button',{name:'Повторить ту же потребность'})).toBeVisible();
  expect(screen.getByRole('button',{name:'Заменить ввод'})).toBeDisabled();
  fireEvent.click(screen.getByRole('button',{name:'Заменить ввод'}));
  expect(screen.getByRole('button',{name:'Повторить ту же потребность'})).toBeVisible();
});
