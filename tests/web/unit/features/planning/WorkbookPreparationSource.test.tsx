import {render, screen} from '@testing-library/react';
import {beforeEach, expect, it, vi} from 'vitest';
import userEvent from '@testing-library/user-event';
import {MemoryRouter} from 'react-router-dom';
import {useState} from 'react';
import {WorkbookPreparationEquipment} from '@/features/planning/WorkbookPreparationEquipment';
import {WorkbookPreparation} from '@/features/planning/WorkbookPreparation';
import {ServiceEditor} from '@/pages/ServiceSettingsPage';
import {managementApi} from '@/shared/api/management';
import {workbooks,type PreparationCandidate} from '@/shared/api/workbooks';
import {patternDefaults,type ServiceConfiguration} from '@/shared/types/management';

vi.mock('@/shared/session/SessionContext',()=>({useSession:()=>({
  profile:{role:'chief_engineer',permissionProfile:'mvp',permissions:['edit_equipment','edit_service','approve_service']},
})}));
vi.mock('@/shared/api/request',()=>({DEMO_MODE:false,request:vi.fn(async()=>({profiles:[]}))}));
const catalog={systems:[{id:'air',code:'AIR',name:'Воздух'}],equipment_types:[],skills:[],operations:[]};
const candidate=(field:PreparationCandidate['field'],value:string,row=4,rule='recognized_header'):PreparationCandidate=>({
  field,value,raw:value,sheet:'Лист1',row,column:'B',address:`B${row}`,rule,confirmation:'unconfirmed',formula:false,
});
const source={
  book_id:'source-book',version:1,source_sha256:'a'.repeat(64),sheet:'Лист1',header_row:2,
  row:{row:4,code:'1.1',title:'Кроссовая 1',group:'Очистка фильтра',kind:'ТО1',frequency:'1/мес',source_hours:'0.3',marks:[],
    candidates:[candidate('operation','Кроссовая 1'),candidate('room','Кроссовая 1',4,'source_hierarchy_room'),
      candidate('group','Очистка фильтра',3,'source_operation_hierarchy'),
      candidate('kind','ТО1'),candidate('frequency','1/мес'),candidate('duration','0.3')]},
};
beforeEach(()=>{vi.restoreAllMocks();vi.spyOn(managementApi,'catalog').mockResolvedValue(catalog);});
it('keeps source coordinates and proposes a room, never a physical asset identity',async()=>{
  const save=vi.spyOn(managementApi,'saveEquipment');
  const user=userEvent.setup();
  render(<WorkbookPreparationEquipment sourceContext={source} onCancel={()=>{}} onSaved={()=>{}} onBusy={()=>{}}/>);
  expect(await screen.findByLabelText('Помещение или место установки')).toHaveValue('Кроссовая 1');
  expect(screen.getByLabelText('Инвентарный номер')).toHaveValue('');
  expect(screen.getByLabelText('Название оборудования')).toHaveValue('');
  expect(screen.getByLabelText('Инженерная система')).toHaveValue('');
  expect(screen.getByText(/V1.*Лист1/)).toBeVisible();
  await user.click(screen.getByText('Проверить исходные сведения',{selector:'summary'}));
  expect(screen.getByText(/B3/)).toBeVisible();
  expect(screen.getByText('Помещение · Лист1!B4')).toBeVisible();
  expect(save).not.toHaveBeenCalled();
});
it('proposes the parent operation but does not convert printed hours into a labour norm',()=>{
  render(<ServiceEditor sourceContext={source} initial={null} today="2026-12-10" catalog={catalog} systemId="air"
    mayPublish onClose={()=>{}} onSave={vi.fn()}/>);
  expect(screen.getByLabelText('Название обслуживания')).toHaveValue('Очистка фильтра');
  expect(screen.getByLabelText('Код операции')).toHaveValue('');
  expect(screen.getByLabelText('Вид ТО')).toHaveValue('ТО1');
  expect(screen.getByLabelText('Исходная норма труда')).toHaveValue(null);
  expect(screen.getByLabelText('Длительность работы, минут')).toHaveValue(null);
  expect(screen.getByRole('checkbox',{name:'Утвердить и опубликовать (главный инженер)'})).not.toBeChecked();
});
it.each(['ТОр','ТО2*'])('does not silently replace unrecognized source kind %s with TO2',kind=>{
  const context={...source,row:{...source.row,candidates:[candidate('operation','Очистка'),candidate('kind',kind)]}};
  render(<ServiceEditor sourceContext={context} initial={null} today="2026-12-10" catalog={catalog} systemId="air"
    mayPublish onClose={()=>{}} onSave={vi.fn()}/>);
  expect(screen.getByLabelText('Вид ТО')).toHaveValue('');
  expect(screen.getByLabelText('Вид ТО')).toBeRequired();
});
it('does not copy formula-derived or truncated text into a proposed operation',()=>{
  const context={...source,row:{...source.row,candidates:[
    {...candidate('operation','Не подтверждено'),formula:true},
    {...candidate('group','Обрезано',3,'source_operation_hierarchy'),raw_truncated:true},
    candidate('room','Кроссовая 1',4,'source_hierarchy_room'),
  ]}};
  render(<ServiceEditor sourceContext={context} initial={null} today="2026-12-10" catalog={catalog} systemId="air"
    mayPublish onClose={()=>{}} onSave={vi.fn()}/>);
  expect(screen.getByLabelText('Название обслуживания')).toHaveValue('');
});
it('gives a saved draft priority over new source proposals',()=>{
  const initial:ServiceConfiguration={
    code:'FILTER',title:'Сохранённое название',instructions:'Сохранённая инструкция',maintenance_type:'ТО3',
    pattern:patternDefaults('2026-12-01','month'),valid_from:'2026-12-01',valid_until:null,
    crew_size:2,norm_value:'1.5',norm_unit:'person_hour',duration_minutes:45,enabled:false,
    qualification_ids:[],checklist:[],allowed_lead_days:0,methodology_ref:'Методика',measurement_requirements:[],required_acts:[],
  };
  render(<ServiceEditor sourceContext={source} initial={initial} today="2026-12-10" catalog={catalog} systemId="air"
    mayPublish onClose={()=>{}} onSave={vi.fn()}/>);
  expect(screen.getByLabelText('Название обслуживания')).toHaveValue('Сохранённое название');
  expect(screen.getByLabelText('Вид ТО')).toHaveValue('ТО3');
  expect(screen.getByLabelText('Исходная норма труда')).toHaveValue(1.5);
});
it('passes the explicitly selected source row to equipment and keeps unsaved input when returning',async()=>{
  vi.spyOn(workbooks,'preparation').mockResolvedValue({
    source_sha256:source.source_sha256,source_sheets:['Лист1'],choices:[],revision:0,
    sheets:[{name:'Лист1',sections:[{header_row:2,title:'Воздух',axis:'days',month:1,rows:[source.row]}]}],
    settings:null,settings_by_sheet:{},suggestions:{},
  });
  const user=userEvent.setup();
  render(<MemoryRouter><WorkbookPreparation id={source.book_id} version={1} sheet="Лист1" open portalTarget={null}
    onClose={()=>{}} onApplied={()=>{}} onIssue={()=>{}}/></MemoryRouter>);
  const add=await screen.findByRole('button',{name:'Добавить оборудование · строка 4'});
  expect(screen.getByRole('group',{name:'Работы и привязки'}).compareDocumentPosition(
    screen.getByRole('group',{name:'Лист и правила календаря'}))&Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  await user.click(add);
  expect(await screen.findByLabelText('Помещение или место установки')).toHaveValue('Кроссовая 1');
  await user.type(screen.getByLabelText('Название оборудования'),'Подтверждённое название');
  await user.click(screen.getByRole('button',{name:'К сопоставлению'}));
  await user.click(screen.getByRole('button',{name:'Добавить оборудование · строка 4'}));
  expect(screen.getByLabelText('Название оборудования')).toHaveValue('Подтверждённое название');
});
it.each([false,true])('reopens the saved service enabled=%s with its binding rather than creating it again',async enabled=>{
  const create=vi.spyOn(managementApi,'saveEquipment').mockResolvedValue({
    equipment_id:'equipment',system_id:'air',asset_code:'ASSET',name:'Подтверждённая единица',revision:1,
  } as Awaited<ReturnType<typeof managementApi.saveEquipment>>);
  const save=vi.spyOn(managementApi,'saveService').mockImplementation(async(_equipment,value)=>({
    ...value,binding_id:'binding',revision:1,rule_version:1,
  }));
  const user=userEvent.setup();
  render(<WorkbookPreparationEquipment sourceContext={source} onCancel={()=>{}} onSaved={()=>{}} onBusy={()=>{}}/>);
  await user.type(await screen.findByLabelText('Инвентарный номер'),'ASSET');
  await user.type(screen.getByLabelText('Название оборудования'),'Подтверждённая единица');
  await user.selectOptions(screen.getByLabelText('Инженерная система'),'air');
  await user.click(screen.getByRole('checkbox',{name:'Подтверждаю добавление оборудования в реестр текущего объекта'}));
  await user.click(screen.getByRole('button',{name:'Добавить в реестр'}));
  await user.click(await screen.findByRole('button',{name:'Настроить операцию ТО'}));
  await user.type(await screen.findByLabelText('Код операции'),'FILTER');
  await user.click(screen.getByText('Методика и доказательства',{selector:'summary span'}));
  await user.click(screen.getByLabelText('Инструкция'));
  await user.paste('Сверить и очистить по методике.');
  if(enabled){
    await user.click(screen.getByText('Трудоёмкость и состав',{selector:'summary span'}));
    await user.type(screen.getByLabelText('Исходная норма труда'),'1.5');
    await user.selectOptions(screen.getByLabelText('Единица нормы'),'person_hour');
    await user.type(screen.getByLabelText('Длительность работы, минут'),'90');
    await user.click(screen.getByLabelText('Документ и раздел утверждённой методики'));
    await user.paste('Синтетический тест, раздел 1');
    await user.click(screen.getByRole('checkbox',{name:'Утвердить и опубликовать (главный инженер)'}));
  }
  await user.click(screen.getByRole('button',{name:'Сохранить обслуживание'}));
  await user.click(await screen.findByRole('button',{name:enabled?'Открыть регламент ТО':'Открыть черновик ТО'}));
  await user.click(screen.getByRole('button',{name:'Сохранить обслуживание'}));
  expect(save).toHaveBeenLastCalledWith('equipment',expect.objectContaining({enabled,expected_revision:1}),'binding');
  expect(create).toHaveBeenCalledTimes(1);
});
it('keeps the equipment form when the preparation dialog is closed and reopened',async()=>{
  vi.spyOn(workbooks,'preparation').mockResolvedValue({
    source_sha256:source.source_sha256,source_sheets:['Лист1'],choices:[],revision:0,
    sheets:[{name:'Лист1',sections:[{header_row:2,title:'Воздух',axis:'days',month:1,rows:[source.row]}]}],
    settings:null,settings_by_sheet:{},suggestions:{},
  });
  function Workspace(){
    const [open,setOpen]=useState(true);
    return <><button onClick={()=>setOpen(true)}>Открыть подготовку</button>
      <WorkbookPreparation id={source.book_id} version={1} sheet="Лист1" open={open} portalTarget={null}
        onClose={()=>setOpen(false)} onApplied={()=>{}} onIssue={()=>{}}/></>;
  }
  const user=userEvent.setup();render(<MemoryRouter><Workspace/></MemoryRouter>);
  await user.click(await screen.findByRole('button',{name:'Добавить оборудование · строка 4'}));
  await user.type(await screen.findByLabelText('Инвентарный номер'),'KEEP');
  await user.click(screen.getByRole('button',{name:'Закрыть окно'}));
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  await user.click(screen.getByRole('button',{name:'Открыть подготовку'}));
  expect(screen.getByLabelText('Инвентарный номер')).toHaveValue('KEEP');
});
