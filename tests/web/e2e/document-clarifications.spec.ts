import {test,expect} from '@playwright/test';
import {join} from 'node:path';

test('document clarifications interactive',async({page,browser})=>{
  test.skip(!process.env.FIXRATE_E2E_CLARIFY_BOOK||!process.env.FIXRATE_E2E_OUTPUT,
    'Isolated clarifications fixture only');
  test.setTimeout(180000);
  const password=process.env.FIXRATE_TEST_PASSWORD!;
  const login=async(target:typeof page,email:string)=>{
    await target.goto('/login');
    await target.getByLabel('Email',{exact:true}).fill(email);
    await target.getByLabel('Пароль',{exact:true}).fill(password);
    await target.getByRole('button',{name:'Войти',exact:true}).click();
    await expect(target).not.toHaveURL(/\/login$/);
  };
  await page.setViewportSize({width:1440,height:960});
  await login(page,'school-0@example.test');
  await page.goto('/documents');
  await page.getByLabel('Выбрать файлы Excel').setInputFiles(process.env.FIXRATE_E2E_CLARIFY_BOOK!);
  await page.getByRole('button',{name:'Загрузить и проверить'}).click();
  const works=page.getByRole('region',{name:'Работы из документа'});
  await works.waitFor({timeout:30000});
  const questions=page.getByRole('region',{name:'Вопросы по документу'});
  await expect(questions).toBeVisible({timeout:20000});
  await expect(page.getByText('Указать данные в этой карточке').first()).toBeVisible();
  const card=questions.locator('article').filter({hasText:'Не указана длительность'});
  await expect(card).toBeVisible();
  await card.getByLabel('Длительность',{exact:true}).fill('20');
  await card.getByRole('button',{name:'Подтвердить',exact:true}).click();
  await expect(works.getByText(/Готово к планированию · 2/)).toBeVisible({timeout:20000});
  await expect(works.getByText(/Проверка связи/).first()).toBeVisible();
  await works.getByRole('button',{name:'Открыть строку в таблице',exact:true}).first().click();
  await expect(page).toHaveURL(/excelRow=\d+/);
  await expect(page.locator('[role="gridcell"][aria-selected="true"]').first()).toBeVisible({timeout:20000});
  await page.getByRole('tab',{name:'Работы',exact:true}).click();
  await expect(works).toBeVisible();
  await page.screenshot({path:join(process.env.FIXRATE_E2E_OUTPUT!,'clarifications-resolved-1440.png'),animations:'disabled'});

  await page.getByRole('button',{name:'Подготовить график',exact:true}).click();
  const board=page.getByRole('region',{name:'План ТО'});
  await expect(board).toBeVisible({timeout:30000});
  await expect(board.getByText(/Черновик/).first()).toBeVisible({timeout:30000});
  const staffing=page.getByRole('region',{name:'Хватит ли сотрудников'});
  await expect(staffing).toBeVisible();
  await staffing.getByRole('button',{name:'Проверить',exact:true}).click();
  await expect(staffing.getByText('Известная нагрузка')).toBeVisible({timeout:15000});
  await expect(staffing.getByText('Пик дня')).toBeVisible();
  await page.screenshot({path:join(process.env.FIXRATE_E2E_OUTPUT!,'clarifications-plan-1440.png'),animations:'disabled'});

  const analysisId=new URL(page.url()).searchParams.get('analysis')!;
  let plan=await (await page.request.get(`/api/v1/maintenance/document-analyses/${analysisId}/training-plan`)).json();
  expect(plan.jobs.length).toBe(7);
  expect(plan.unplaced.length).toBe(0);
  for(const name of ['Согласовать план','Сформировать наряды','Выдать задания исполнителям']){
    await board.getByRole('button',{name,exact:true}).click();
    await board.getByRole('button',{name:'Подтвердить',exact:true}).click();
  }
  await expect(board.getByText(/Задания выданы исполнителям/).first()).toBeVisible({timeout:30000});
  plan=await (await page.request.get(`/api/v1/maintenance/document-analyses/${analysisId}/training-plan`)).json();
  expect(plan.jobs.length).toBe(7);
  const first=plan.jobs[0];

  const person=await browser.newPage({baseURL:process.env.FIXRATE_BASE_URL,viewport:{width:390,height:844},hasTouch:true,isMobile:true});
  try{
    await login(person,`school-${first.worker}@example.test`);
    await person.goto(`/executor/tasks/${first.task_id}`);
    await person.getByRole('button',{name:'Приступить к работе',exact:true}).click();
    await person.getByPlaceholder('Введите ответ').first().fill('Норма');
    await person.getByRole('button',{name:/Далее: отчёт/}).click();
    await person.getByLabel('Что выполнено и какие замечания остались').fill('Осмотр выполнен, замечаний нет');
    await person.getByRole('button',{name:'Сдать работу',exact:true}).click();
    await person.getByRole('button',{name:'Подтвердить сдачу',exact:true}).click();
    await expect.poll(async()=>{
      const data=await (await page.request.get(`/api/v1/maintenance/ui/tasks/${first.task_id}`)).json();
      return data.task.state;
    },{timeout:30000}).toBe('submitted');
    await person.screenshot({path:join(process.env.FIXRATE_E2E_OUTPUT!,'clarifications-mobile-submitted-390.png'),animations:'disabled'});
  }finally{await person.close();}

  await page.goto(`/quality/${first.task_id}`);
  await page.getByLabel('Причина решения').fill('Проверено главным инженером');
  await page.getByRole('button',{name:'Принять работу',exact:true}).click();
  await page.getByRole('button',{name:'Подтвердить приёмку',exact:true}).click();
  await expect.poll(async()=>{
    const data=await (await page.request.get(`/api/v1/maintenance/ui/tasks/${first.task_id}`)).json();
    return data.task.state;
  },{timeout:30000}).toBe('accepted');

  await page.goto(`/documents?analysis=${analysisId}&tab=plan`);
  await expect(page.getByRole('region',{name:'План ТО'})).toBeVisible({timeout:30000});
  const next=page.getByRole('link',{name:'Подготовить следующий месяц'});
  await expect(next).toBeVisible();
  await next.click();
  await expect(page).toHaveURL(/mode=requirements/);
  await expect(page).toHaveURL(/requirements_start=2027-02-01/);
  await page.setViewportSize({width:390,height:844});
  expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBe(true);
});
