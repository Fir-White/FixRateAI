// Run with the local Penpot execute_code tool in the existing FixRate E3 file.
const fileId = "13ac3151-58c1-801c-8008-f58dd579cd50";
const pageName = "FixRate Field · Мобильное рабочее место";
if (penpot.currentFile.id !== fileId) throw Error("Open the FixRate E3 file");
const page = penpotUtils.getPageByName(pageName) || penpot.createPage();
if (page.name !== pageName) page.name = pageName;
if (penpot.currentPage.id !== page.id) await penpot.openPage(page);

const C = {
  canvas: "#0A1419", panel: "#11232B", line: "#2C424C", text: "#EEF5F6",
  muted: "#ACC2CA", accent: "#81E5D5", accentInk: "#092D2D",
  active: "#173C3B", warn: "#FFD397", warnBg: "#352B21",
};
const titles = {
  login: "Вход", day: "Мой день", tasks: "Мои задания", calendar: "Календарь",
  detail: "Подготовка к работе", checklist: "Чек-лист", photo: "Фотографии",
  report: "Проверка отчёта", submitted: "Отчёт на проверке", rework: "На доработке",
  ai: "ИИ-помощник", inbox: "Уведомления", more: "Ещё", profile: "Профиль",
  reports: "Мои отчёты", offline: "Нет связи",
};
const short = { day:"День", tasks:"Задания", calendar:"Календарь", more:"Ещё" };
const icons = {
  day:"M3 10l9-7 9 7v10H3z M9 20v-6h6v6",
  tasks:"M9 6h11M9 12h11M9 18h11M3 6l2 2 2-3M3 12l2 2 2-3M3 18l2 2 2-3",
  calendar:"M4 5h16v15H4z M4 10h16M8 3v4M16 3v4M8 14h2M14 14h2",
  more:"M5 12h.1 M12 12h.1 M19 12h.1",
  back:"M15 5l-7 7 7 7",
  inbox:"M6 16h12l-1.5-3.5V9a4.5 4.5 0 0 0-9 0v3.5z M10 19a2 2 0 0 0 4 0",
  camera:"M3 7h4l2-3h6l2 3h4v13H3z M16 13a4 4 0 1 0-8 0 4 4 0 1 0 8 0",
};
const s = Object.fromEntries(Object.keys(titles).map(key => [key,
  penpot.root.children.find(item => item.type === "board" && item.name === `${titles[key]} · ${key}`),
]));
const font = penpot.fonts.findByName("IBM Plex Sans");
const weight = n => font?.variants.find(v => Number(v.fontWeight) === n);
const place = (board, item, x, y) => {
  board.appendChild(item); item.x = board.x + x; item.y = board.y + y;
  return item;
};
function rect(b, name, x, y, w, h, fill, radius = 0, border) {
  const r = penpot.createRectangle();
  r.name = name; r.resize(w, h); r.borderRadius = radius;
  r.fills = [{fillColor:fill, fillOpacity:1}];
  if (border) r.strokes = [{strokeColor:border,strokeWidth:1,strokeOpacity:1,strokeAlignment:"inner",strokeStyle:"solid"}];
  return place(b,r,x,y);
}
function text(b, content, x, y, w, size=15, color=C.text, bold=false, align="left") {
  const t = penpot.createText(content);
  if (font) font.applyToText(t,weight(bold ? 600 : 400));
  t.fontSize = String(size); t.fills = [{fillColor:color,fillOpacity:1}]; t.align = align;
  t.resize(w,Math.ceil(size*1.5)); t.growType="auto-height";
  return place(b,t,x,y);
}
function icon(b, name, x, y, color=C.muted) {
  const node=penpot.createShapeFromSvg(`<svg xmlns="http://www.w3.org/2000/svg" width="24" height="24" viewBox="0 0 24 24"><path d="${icons[name]}" fill="none" stroke="${color}" stroke-width="${name==="more"?3.2:1.7}" stroke-linecap="round" stroke-linejoin="round"/></svg>`);
  if (node) place(b,node,x,y);
}
function tap(b, target, x, y, w, h) {
  const r = rect(b,`Переход · ${target}`,x,y,w,h,C.canvas);
  r.opacity = 0.001;
}
function button(b,label,y,target,{x=20,w=350,primary=true}={}) {
  rect(b,label,x,y,w,50,primary?C.accent:C.panel,12,primary?null:C.line);
  text(b,label,x+8,y+14,w-16,16,primary?C.accentInk:C.text,true,"center");
  if (target) tap(b,target,x,y,w,50);
}
function row(b,title,subtitle,y,target,height=73) {
  rect(b,title,20,y,350,height,C.panel,12,C.line);
  text(b,title,34,y+12,285,16,C.text,true);
  if (subtitle) text(b,subtitle,34,y+37,295,13,C.muted);
  if (target) { text(b,"›",335,y+18,18,23,C.accent); tap(b,target,20,y,350,height); }
}
function heading(b,label,title,caption) {
  text(b,label,20,84,350,12,C.accent,true);
  text(b,title,20,106,350,31,C.text,true);
  if (caption) text(b,caption,20,153,350,15,C.muted);
}
function note(b,title,caption,y) {
  rect(b,title,20,y,350,80,C.warnBg,12);
  text(b,title,35,y+10,320,16,C.warn,true);
  text(b,caption,35,y+36,318,14,C.text);
}
function footer(b,label,target) {
  rect(b,"Панель действия",0,762,390,82,C.canvas);
  rect(b,"Разделитель",0,762,390,1,C.line);
  button(b,label,773,target);
}
function nav(b,selected) {
  rect(b,"Нижняя навигация",0,760,390,84,C.canvas);
  rect(b,"Разделитель",0,760,390,1,C.line);
  Object.keys(short).forEach((key,i) => {
    const x=5+i*95;
    if (key===selected) rect(b,"Активная вкладка",x+22,767,51,30,C.active,15);
    icon(b,key,x+35,770,key===selected?C.accent:C.muted);
    text(b,short[key],x,801,95,12,key===selected?C.accent:C.muted,key===selected,"center");
    if (key!==selected) tap(b,key,x,762,95,66);
  });
}
function head(b, back) {
  if (back) { icon(b,"back",22,21,C.accent); tap(b,back,8,6,48,52); }
  text(b,"FixRate AI",back?58:20,17,240,22,C.text,true);
  icon(b,"inbox",335,19);
  if (b!==s.inbox) tap(b,"inbox",322,6,48,50);
  rect(b,"Разделитель",0,65,390,1,C.line);
}
function tabs(b, selected) {
  for (const [i,key] of ["checklist","photo","report"].entries()) {
    const x=20+118*i;
    rect(b,titles[key],x,191,114,46,key===selected?C.active:C.panel,9,C.line);
    text(b,["Чек-лист","Фото","Отчёт"][i],x,204,114,14,key===selected?C.accent:C.text,true,"center");
    if (key!==selected) tap(b,key,x,191,114,46);
  }
}
const order="Осмотр запорной арматуры";
const placeLabel="Тепловой пункт · корпус 2";
const queueLabel="ТО-017 · " + placeLabel;

const build = {
  login(b) {
    heading(b,"ПОЛЕВОЕ РАБОЧЕЕ МЕСТО","Вход в FixRate AI","Введите рабочую почту и пароль");
    row(b,"Рабочая почта","name@example.ru",236);
    row(b,"Пароль","Введите пароль",322);
    button(b,"Войти",430,"day");
  },
  day(b) {
    head(b); heading(b,"ВТОРНИК, 1 ДЕКАБРЯ","Мой день","Сосновый парк · 3 задания на сегодня");
    rect(b,"Текущая работа",20,203,350,247,C.panel,16,C.line);
    rect(b,"В работе",36,219,90,28,C.active,14);
    text(b,"В работе",36,225,90,12,C.accent,true,"center");
    text(b,order,36,258,310,23,C.text,true);
    text(b,placeLabel,36,326,310,14,C.muted);
    text(b,"Сегодня в 09:30",36,350,310,14,C.muted);
    button(b,"Продолжить работу",385,"checklist",{x:36,w:318});
    row(b,"1 задание на доработке","Причина и сохранённая попытка",467,"rework");
    text(b,"Далее сегодня",20,561,350,19,C.text,true);
    row(b,"Проверка манометра","14:30 · Насосная · корпус 1",591,"detail");
    nav(b,"day");
  },
  tasks(b) {
    head(b); heading(b,"РАБОТЫ НА ОБЪЕКТЕ","Мои задания","Поиск по работе или оборудованию");
    row(b,"Поиск заданий…",null,191,null,49);
    button(b,"Сегодня    ·    Все фильтры",253,"calendar",{primary:false});
    row(b,order,"09:30 · В работе · Тепловой пункт",322,"checklist");
    row(b,"Проверка манометра","14:30 · Назначено · Насосная",407,"detail");
    row(b,"Осмотр насосной группы","Просрочено · На доработке",492,"rework");
    nav(b,"tasks");
  },
  calendar(b) {
    head(b); heading(b,"НЕДЕЛЯ 30 НОЯБ. — 6 ДЕК.","Мой календарь","Работы по времени объекта");
    ["Пн","Вт","Ср","Чт","Пт","Сб","Вс"].forEach((d,i) => {
      const x=20+i*50; rect(b,d,x,198,48,70,i===1?C.active:C.panel,9);
      text(b,d,x,208,48,12,C.muted,false,"center");
      text(b,i===0?"30":String(i),x,231,48,18,i===1?C.accent:C.text,true,"center");
    });
    text(b,"Вторник, 1 декабря · 2 работы",20,295,350,18,C.text,true);
    row(b,order,"09:30 · Тепловой пункт",337,"checklist");
    row(b,"Проверка манометра","14:30 · Насосная",423,"detail");
    nav(b,"calendar");
  },
  detail(b) {
    head(b,"tasks"); heading(b,"ПЕРЕД НАЧАЛОМ", "Подготовка",queueLabel);
    text(b,order,20,197,350,24,C.text,true);
    note(b,"Безопасность","Прочитайте требования действующего регламента до начала.",256);
    row(b,"Технологическая инструкция","Утверждённый текст · источник и редакция",353,null);
    row(b,"Инструменты и материалы","Указаны в утверждённой инструкции",436,null);
    button(b,"Спросить ИИ по наряду",530,"ai",{primary:false});
    footer(b,"Приступить к работе","checklist");
  },
  checklist(b) {
    head(b,"tasks"); heading(b,"В РАБОТЕ","Чек-лист",queueLabel); tabs(b,"checklist");
    text(b,"2 из 4 обязательных пунктов",20,259,350,14,C.muted,true);
    rect(b,"Шкала",20,286,350,5,C.line,3);
    rect(b,"Прогресс",20,286,175,5,C.accent,3);
    row(b,"Проверить состояние корпуса","Обязательно · выполнено",313,null);
    row(b,"Зафиксировать давление","Обязательно · значение, МПа",399,null);
    row(b,"Общий вид арматуры","Нужны фото до и после",485,"photo");
    button(b,"Спросить ИИ по наряду",580,"ai",{primary:false});
    footer(b,"Далее: фотографии","photo");
  },
  photo(b) {
    head(b,"checklist"); heading(b,"В РАБОТЕ","Фотографии",queueLabel); tabs(b,"photo");
    text(b,"Общий вид арматуры · 1 из 2",20,259,350,18,C.text,true);
    row(b,"До работы","Загружено",309,null);
    row(b,"После работы","Снимите с того же ракурса",396,null);
    button(b,"Снять фото после",483,"offline");
    button(b,"Спросить ИИ о снимке",547,"ai",{primary:false});
    footer(b,"Далее: проверить отчёт","report");
  },
  report(b) {
    head(b,"photo"); heading(b,"ПЕРЕД СДАЧЕЙ","Проверка отчёта",queueLabel); tabs(b,"report");
    row(b,"Чек-лист","4 из 4 обязательных пунктов",255,"checklist");
    row(b,"Фотографии","2 из 2 · на сервере",341,"photo");
    row(b,"Фактические данные","Время, показания и документы",427,null);
    row(b,"Комментарий к работе","Добавьте замечания при необходимости",513,null);
    text(b,"Комплектность подтвердит сервер.",20,613,350,14,C.muted);
    footer(b,"Передать инженеру","submitted");
  },
  submitted(b) {
    head(b,"reports"); heading(b,"ОТПРАВЛЕНО","Отчёт на проверке",queueLabel);
    row(b,"Инженер получил отчёт","О решении сообщим в уведомлениях",217,"inbox");
    footer(b,"Вернуться к заданиям","tasks");
  },
  rework(b) {
    head(b,"tasks"); heading(b,"ВОЗВРАЩЕНО ИНЖЕНЕРОМ","На доработке",queueLabel);
    note(b,"Причина возврата","На фото после работы не видно маркировку.",215);
    row(b,"Предыдущая попытка","Ответы, фото и решение инженера",314,"reports");
    button(b,"Обсудить замечание с ИИ",415,"ai",{primary:false});
    footer(b,"Начать новую попытку","checklist");
  },
  ai(b) {
    head(b,"detail"); heading(b,"КОНТЕКСТ · ТО-017","ИИ-помощник",order);
    row(b,"Что сделать дальше?","Можно выбрать вопрос или написать свой",205,null);
    row(b,"Что нужно сфотографировать?","Фотографии из текущего задания",291,null);
    row(b,"Ответ помощника","Уточните требование по утверждённому регламенту.",405,null,90);
    row(b,"Напишите вопрос…","Прикрепить фото или файл",720,null);
  },
  inbox(b) {
    head(b,"day"); heading(b,"СОБЫТИЯ ПО ЗАДАНИЯМ","Уведомления","Новые · 2");
    row(b,"Работа на доработке","ТО-017 · замечание инженера · 11:20",204,"rework");
    row(b,"Назначено задание","Проверка манометра · сегодня в 14:30",289,"detail");
    button(b,"Вернуться на «Мой день»",418,"day",{primary:false});
  },
  more(b) {
    head(b); heading(b,"РАБОЧЕЕ МЕСТО","Ещё","Сосновый парк · исполнитель");
    row(b,"Мои отчёты","Черновики, отправленные и решения",194,"reports");
    row(b,"ИИ-помощник","Диалоги и история действий",277,"ai");
    row(b,"Мои смены и оборудование","Рабочее расписание и паспорта",360,null);
    row(b,"Профиль","Учётная запись и выбор объекта",443,"profile");
    nav(b,"more");
  },
  profile(b) {
    head(b,"more"); heading(b,"УЧЁТНАЯ ЗАПИСЬ","Профиль","Иван Волков · исполнитель");
    row(b,"Рабочий объект","Сосновый парк",207,null);
    row(b,"Почта и пароль","Меняются после подтверждения",293,null);
    button(b,"Выйти из учётной записи",406,"login",{primary:false});
  },
  reports(b) {
    head(b,"more"); heading(b,"ОТЧЁТЫ ПО НАРЯДАМ","Мои отчёты","Черновики и решения инженера");
    row(b,order,"Черновик · в работе",208,"report");
    row(b,"Проверка манометра","На проверке",295,"submitted");
    row(b,"Осмотр насосной группы","На доработке",382,"rework");
    nav(b,"more");
  },
  offline(b) {
    head(b,"photo"); heading(b,"ФОТО ОСТАЛОСЬ НА ТЕЛЕФОНЕ","Нет связи",queueLabel);
    note(b,"Снимок ещё не на сервере","Откройте этот наряд после восстановления связи.",213);
    row(b,"После работы","Ожидает отправки",318,null);
    footer(b,"Вернуться к фотографиям","photo");
  },
};
const block = penpot.history.undoBlockBegin();
try {
  Object.keys(titles).forEach((key,i) => {
    if (typeof FIELD_BATCH !== "undefined" && Math.floor(i / 4)!==FIELD_BATCH) return;
    if (s[key]) return;
    const b=penpot.createBoard(); b.name=`${titles[key]} · ${key}`; b.resize(390,844);
    b.x=(i%5)*442; b.y=Math.floor(i/5)*896;
    b.fills=[{fillColor:C.canvas,fillOpacity:1}]; s[key]=b; build[key](b);
  });
  for (const board of Object.values(s).filter(Boolean)) {
    for (const shape of board.children.filter(shape=>shape.name.startsWith("Переход · "))) {
      const dest=s[shape.name.slice("Переход · ".length)];
      if (dest && !shape.interactions.length) shape.addInteraction("click",{type:"navigate-to",destination:dest});
    }
  }
  if (s.day && !page.flows.some(f=>f.name==="Полевой сценарий")) page.createFlow("Полевой сценарий",s.day);
} finally {
  penpot.history.undoBlockFinish(block);
}
penpot.viewport.zoomIntoView([s.day,s.checklist,s.report].filter(Boolean));
return {
  fileId,pageId:page.id,flow:page.flows.find(f=>f.name==="Полевой сценарий")?.id,
  boards:Object.entries(s).filter(([,b])=>b).map(([key,b])=>({
    key,id:b.id,width:b.width,height:b.height,editableTexts:b.children.filter(x=>x.type==="text").length,
    interactions:b.children.filter(x=>x.interactions?.length).length,
  })),
  invalidTargets:Object.values(s).filter(Boolean).flatMap(b=>b.children.filter(x=>x.name.startsWith("Переход · ")).map(x=>[
    x.name.slice("Переход · ".length),x.x-b.x,x.y-b.y,x.width,x.height,
  ])).filter(([key,x,y,w,h])=>!s[key]||w<44||h<44||x<0||y<0||x+w>390||y+h>844).length,
};
