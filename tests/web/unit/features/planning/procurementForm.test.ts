import {describe,expect,it} from 'vitest';
import {newDemandForm,parseDemandForm} from '@/features/planning/procurementForm';

const source={kind:'occurrence' as const,occurrence_id:'root',equipment_id:'equipment'};
const valid=()=>({...newDemandForm(),source,source_label:'Насос / осмотр',item_code:'A',name:'Фильтр',unit:'шт',quantity:'2',
  quantity_basis:'Подтверждено инженером',confirmed:true});

describe('explicit manual demand facts',()=>{
  it('does not invent a price, dates, lead time or source',()=>{
    const blank=newDemandForm();
    expect(blank.source).toBeNull();expect(parseDemandForm(blank).facts).toBeNull();
    const facts=parseDemandForm(valid()).facts!;
    expect(facts).toMatchObject({quantity:'2',unit_price:null,price_basis:null,price_on:null,needed_on:null,
      lead_time_months:null,purchase_day:null,source,active:true,modification:''});
  });
  it('keeps exact decimal values and only emits explicitly known price facts',()=>{
    const value={...valid(),quantity:'999999999999,999',price_known:true,unit_price:'100,25',
      price_basis:'Прошлая закупка',price_on:'2026-12-09'};
    expect(parseDemandForm(value).facts).toMatchObject({quantity:'999999999999.999',unit_price:'100.25',price_on:'2026-12-09'});
    expect(parseDemandForm({...value,price_known:false}).facts).toMatchObject({unit_price:null,price_basis:null,price_on:null});
  });
  it.each(['','0','-1','NaN','1e3','1.0001','1000000000000'])('blocks invalid quantity %s without rounding',quantity=>{
    const result=parseDemandForm({...valid(),quantity});
    expect(result.facts).toBeNull();expect(result.errors.quantity).toBeTruthy();
  });
  it('requires evidence for an explicit known zero price',()=>{
    expect(parseDemandForm({...valid(),price_known:true,unit_price:'0'}).facts).toBeNull();
    expect(parseDemandForm({...valid(),price_known:true,unit_price:'0',price_basis:'Тестовый ноль',price_on:'2027-01-01'}).facts?.unit_price).toBe('0');
  });
  it('does not substitute a purchase day and rejects incomplete calendar settings',()=>{
    expect(parseDemandForm({...valid(),lead_time_months:'1'}).facts?.purchase_day).toBeNull();
    expect(parseDemandForm({...valid(),lead_time_months:'2',purchase_day:'1',month_end_rule:'clip'}).facts)
      .toMatchObject({lead_time_months:2,purchase_day:{day:1,month_end_rule:'clip'}});
    expect(parseDemandForm({...valid(),purchase_day:'31'}).facts).toBeNull();
    expect(parseDemandForm({...valid(),lead_time_months:'1.0'}).facts).toBeNull();
  });
  it('requires fresh confirmation and validates dates rather than normalizing impossible days',()=>{
    expect(parseDemandForm({...valid(),confirmed:false}).facts).toBeNull();
    expect(parseDemandForm({...valid(),needed_on:'2027-02-29'}).facts).toBeNull();
    expect(parseDemandForm({...valid(),needed_on:'2028-02-29'}).facts?.needed_on).toBe('2028-02-29');
  });
  it('rejects malformed date strings without throwing',()=>{
    expect(parseDemandForm({...valid(),needed_on:'2027-99-99'}).facts).toBeNull();
  });
});
