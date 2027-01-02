const get = id => document.getElementById(id);
const publicPauseKind='暫停自助預約';
const isBlock=kind=>kind==='封鎖'||kind===publicPauseKind;
const bookingKindLabel=kind=>kind==='場租'?'預約球位':kind===publicPauseKind?'僅暫停會員自助預約':kind;
const courts = ['開放打位A','開放打位B','VIP','2F-1','2F-2'];
const courtDisplayText = value => String(value ?? "").replace(/1F-([12])(?![0-9])/g, (_, n) => courts[Number(n)-1]).replace(/開放打位 +([AB])/g, "開放打位$1");
const members = ['林小宇','陳小晴','王子安'];
const coaches = ['叢宇教練','震宇教練','Lenna 教練'];
const taipei = date => new Intl.DateTimeFormat('sv-SE',{timeZone:'Asia/Taipei',dateStyle:'short'}).format(date);
const taipeiTime = new Intl.DateTimeFormat('en-GB',{
  hour:'2-digit',minute:'2-digit',timeZone:'Asia/Taipei'
});
const calendarDate = new Intl.DateTimeFormat('zh-TW',{
  month:'long',day:'numeric',weekday:'long',timeZone:'Asia/Taipei'
});
const at = (date, hour) => new Date(date + 'T' + clock(hour) + ':00+08:00').getTime();
function clock(hour) {
  return String(Math.floor(hour)).padStart(2,'0') + (hour % 1 ? ':30' : ':00');
}
const staffHours=[0,24];
function rentalHours(date) {
  const day = new Date(date + 'T12:00:00+08:00').getUTCDay();
  return day === 0 || Number.isNaN(day) ? [] : day === 6 ? [11,19] : [13,21];
}
function publicRentalHours(date) {
  const today=taipei(new Date());
  return date>=today&&date<=shiftDate(today,14)?rentalHours(date):[];
}
let demoDate = new Date(Date.now() + 2 * 86400000);
while (!rentalHours(taipei(demoDate)).length) demoDate = new Date(+demoDate + 86400000);
const firstDate = taipei(demoDate);
const opening = rentalHours(firstDate)[0];
let state = {
  points:[5,4,3], lessons:[8,6,5], availability:{},
  items:[
    {id:'class-demo',kind:'團體課',date:firstDate,court:3,start:opening,end:opening+1,coach:0,students:[0,1,2]},
    {id:'finished-demo',kind:'一對二',date:taipei(new Date(Date.now() - 3 * 86400000)),court:0,start:14,end:15,coach:0,students:[0,1]}
  ]
};
const plans=[['month','月繳'],['quarter','季繳'],['year','年繳']];
state.memberships ??= {};
state.planPoints ??= {};
const planQuota={month:6,quarter:8,year:10};
for(const [member,plan] of Object.entries(state.memberships)) {
  plan.id ??= 'legacy-plan-'+member;
  state.planPoints[plan.id] ??= planQuota[plan.type];
}
const rentalCost=(court,hours)=>hours*(courts[court]==='VIP'?3:1);
const originalCost=item=>item.cost??(item.payment==='plan'?0:1);
function adjustRentalBalance(item,change) {
  if(item.payment==='plan') {
    if(item.planId) state.planPoints[item.planId]+=change;
  } else if(!isTopUpPayment(item.payment)) state.points[item.member]+=change;
}
const planName = plan => plans.find(([id])=>id===plan?.type)?.[1];
function covered(member,date) {
  const plan=state.memberships[member];
  return Boolean(plan && date>=plan.from && date<=plan.until);
}
let revision=-1;
let renderedDay;
let pending=false;
let demoMember=Number(sessionStorage.getItem('unigo-member')||0);
let memberSignedIn=sessionStorage.getItem('unigo-signed-in')==='true';
let cart=JSON.parse(sessionStorage.getItem('unigo-cart')||'[]');
let orderDraft;
let submittedOrderId;
const acceptedCheckoutTerms=new Set();
function receive(payload) {
  if(payload.version<revision) return false;
  const changed=revision!==payload.version;
  state=payload.state;
  revision=payload.version;
  return changed;
}
async function sharedAction(path,body,expectedBooking) {
  pending=true;
  let succeeded=false;
  try {
    const response=await fetch(path,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});
    if(response.status===401&&get('staff-member-lookup').dataset.deskSession==='active') {
      location.replace('/desk/lookup');
      return false;
    }
    if(response.status===413) {
      await syncState(true);
      warn('預約資料超過可送出的大小，這次未儲存。');
      return false;
    }
    const payload=await response.json();
    if(payload?.state) receive(payload);
    if(payload?.member) {
      const index=registrySearch.records.findIndex(member=>member.phone===payload.member.phone);
      if(index>=0) registrySearch.records[index]=payload.member;
    }
    if(!response.ok) {
      await syncState(true);
      const message=payload?.error;
      warn(typeof message==='string'&&/\p{Script=Han}/u.test(message)
        ? message : '系統暫時無法處理，請先確認預約或訂單紀錄，再試一次。');
    } else if(payload?.state) {
      succeeded=true;
    } else {
      throw new Error('Missing application response');
    }
  } catch {
    const synced=await syncState(true);
    if(synced&&path==='/desk/member-booking') {
      succeeded=state.items.some(item=>item.id===body.id&&item.registryMember==='legacy:'+body.phone&&
        (body.action==='cancel'?Boolean(item.cancelledAt):!item.cancelledAt));
    } else if(synced&&expectedBooking) {
      succeeded=state.items.some(item=>!item.cancelledAt&&
        ['id','kind','date','court','start','end','member','payment','planId','cost']
          .every(key=>item[key]===expectedBooking[key]));
    } else if(synced&&path==='/api/orders') {
      succeeded=state.checkoutOrders.some(order=>order.id===body.id&&order.member===body.member);
    }
    if(succeeded) announce('');
    else if(expectedBooking||path==='/desk/member-booking') {
      warn(synced?'尚未查到這筆場地預約結果，請確認行事曆與票券餘額後再試。':
        '暫時無法確認場地預約是否已儲存，請先查看行事曆和票券餘額。');
    } else warn('暫時無法確認操作結果，請先查看預約或訂單紀錄，再試一次。');
  } finally {
    pending=false;
  }
  refresh();
  return succeeded;
}
const save=(expectedBooking)=> {
  const {points,lessons,items,availability,memberships,planPoints}=state;
  return sharedAction('/api/state',{version:revision,state:{points,lessons,items,availability,memberships,planPoints}},expectedBooking);
};
let activeStateSync;
async function syncState(force=false) {
  if(pending&&!force) return;
  if(activeStateSync) {
    if(!force) return activeStateSync;
    await activeStateSync;
    return syncState(true);
  }
  activeStateSync=(async ()=>{
    try {
      const query=force||revision<0?'':'?version='+revision;
      const response=await fetch('/api/state'+query,{cache:'no-store'});
      if(response.status===204) {
        if(!pending&&renderedDay!==taipei(new Date())) refresh();
        return;
      }
      if(!response.ok) throw new Error();
      const payload=await response.json();
      if(!payload?.state||!Number.isInteger(payload.version)) return false;
      if(!pending||force) {
        const changed=receive(payload);
        if(force||changed||renderedDay!==taipei(new Date())) refresh();
      }
      return true;
    } catch {
      if(revision<0) warn('共用試用資料目前無法連線。');
      return false;
    }
  })();
  try {
    return await activeStateSync;
  } finally {
    activeStateSync=undefined;
  }
}

let view = {date:firstDate,court:0,start:opening,duration:1,kind:'場租',member:0,coach:0,students:[]};
let studentQuery='';
let editId;
const blockHours=new Set();
let blockMode="day";
let staffPage='calendar';
let calendarMode='day';
let memberPage='home';
let memberBooking='classes';
let classDate=firstDate;
let memberMessage='';
let memberMessageIsError=false;
const courseTypes=[
  {id:'private',name:'一對一票卡',rule:'教練一對一指導，依你的程度和目標安排練習，從基本動作到揮桿調整，給你個別回饋。下單前，請先透過官方 LINE 詢問課程安排。'},
  {id:'pair',name:'一對二票卡',rule:'兩位學員由同一位教練指導，可和朋友一起練習。教練會依兩人的程度安排練習，並分別給予動作與揮桿回饋。下單前，請先透過官方 LINE 詢問課程安排。'},
  {id:'group',name:'成人團班',rule:'跟著固定班級定期上課，由教練依學員進度安排練習，逐步打好基本動作和揮桿基礎。報名前，請先透過官方 LINE 詢問開班時段。'},
  {id:'flexible',name:'彈性團班',rule:'想依自己的行程安排練習，可以到「預約 → 每日課程」選擇有空位的時段。教練由 UNIGO 統一安排，每次預約使用月費方案 1 堂或扣 9 點。'}
];
const ticketGroups=[
  ['教練課', '', [
    ['private-cong','叢宇教練一對一','10 堂','1 點','6 個月',30000],
    ['private-zhen','震宇教練一對一','10 堂','1 點','6 個月',26000],
    ['private-lenna','Lenna教練一對一','10 堂','1 點','6 個月',20000],
    ['pair-cong','叢宇教練一對二','10 堂','1 點','6 個月',36000],
    ['pair-zhen','震宇教練一對二','10 堂','1 點','6 個月',32000],
    ['pair-lenna','Lenna教練一對二','10 堂','1 點','6 個月',24000]
  ]],
  ['成人團班', '團班由教練安排，請透過官方 LINE 詢問課程與報名。', [
    ['adult-group','成人團班','10 堂','1 點','84 天',10000]
  ]],
  ['彈性團班', '', [
    ['flex-20','彈性團班','20 點','9 點','30 天',3000],
    ['flex-40','彈性團班','40 點','9 點','60 天',5000],
    ['flex-60','彈性團班','60 點','9 點','90 天',7200],
    ['flex-100','彈性團班','100 點','9 點','120 天',11500],
    ['flex-monthly','彈性團班月費方案','8 堂','1 堂','30 天',6000]
  ]],
  ['計次券', '開放打位A、開放打位B每小時扣 1 點，VIP 每小時扣 3 點。票券所列小時數對應同等點數額度。', [
    ['rental-20','計次券','20 小時','1 小時','1 年',16000],
    ['rental-40','計次券','40 小時','1 小時','1 年',30000],
    ['rental-60','計次券','60 小時','1 小時','1 年',42000],
    ['rental-100','計次券','100 小時','1 小時','1 年',60000]
  ]],
  ['會員方案', '', [
    ['monthly-6','月繳','6 小時','1 小時','30 天',4280],
    ['quarterly-8','季繳','每月 8 小時','1 小時','3 個月',12000],
    ['monthly-10','年繳','每月 10 小時','1 小時','1 年',45600]
  ]]
];
const membershipTicketIds=new Set(ticketGroups.find(([group])=>group==='會員方案')[2].map(([id])=>id));
const topUpTickets=[
  ['top-up-silver','白銀','15,000 點',750,'3 個月',15000],
  ['top-up-platinum','白金','28,000 點',2800,'6 個月',28000],
  ['top-up-gold','黃金','50,000 點',7500,'18 個月',50000],
  ['top-up-black','黑金','160,000 點',40000,'18 個月',160000]
];
const topUpRates={'top-up-silver':800,'top-up-platinum':700,'top-up-gold':600,'top-up-black':500};
const isTopUpPayment=payment=>typeof payment==='string'&&payment.startsWith('top-up:');
function topUpBalances(member,excludeId) {
  const spent=new Map();
  for(const item of state.items) {
    if(item.member!==member||item.id===excludeId||!isTopUpPayment(item.payment)) continue;
    spent.set(item.payment,(spent.get(item.payment)||0)+item.cost-(item.refundedPoints||0));
  }
  return state.checkoutOrders.filter(order=>order.member===member).flatMap(order=>
    (order.topUpCredits??[]).map(credit=>{
      const payment='top-up:'+order.id+':'+credit.product;
      return {...credit,payment,rate:topUpRates[credit.product],
        balance:credit.points+credit.bonus-(spent.get(payment)||0)};
    }));
}
function rentalRefund(item) {
  if(isTopUpPayment(item.payment)) {
    return taipei(new Date())<item.date?item.cost:Math.floor(item.cost*7/10);
  }
  return at(item.date,item.start)-Date.now()>=86400000?originalCost(item):0;
}
const ticketsById=new Map(ticketGroups.flatMap(([, , items])=>items).concat(topUpTickets).map(item=>[item[0],item]));
const priceFormat=new Intl.NumberFormat('zh-TW',{style:'currency',currency:'TWD',maximumFractionDigits:0});
const money=amount=>priceFormat.format(amount);
function ticketName(id) {
  const ticket=ticketsById.get(id);
  return ticket?ticket[1]+' '+ticket[2]:courseTypes.find(course=>course.id===id)?.name||'舊版票券';
}
const privateLessonTermsVersion='private-lessons-v1';
const needsPrivateTerms=ids=>ids.some(id=>/^(private-|pair-)/.test(id));
const privateLessonTerms =
  '<details class="ticket-rule"><summary>課程使用期限</summary><ul>'+
  '<li>購買課程後，須於6個月內完成所有課程。</li>'+
  '<li>請學員提前預約上課時段，以利教練及場地安排。</li>'+
  '<li>逾期未使用之課程，依雙方約定及相關法規辦理。</li>'+
  '</ul></details><details class="ticket-rule"><summary>請假及取消規定</summary><ul>'+
  '<li>如需更改或取消課程，請至少提前24小時告知。</li>'+
  '<li>若於上課當天取消、臨時請假或未出席，將視同已使用一次課程，並扣除一堂課程堂數。</li>'+
  '<li>如遇不可抗力或特殊情況，將由雙方另行協調。</li>'+
  '</ul></details><details class="ticket-rule"><summary>退費規定</summary>'+
  '<p>如因個人因素需辦理退費，退費金額依以下方式計算：</p><ul>'+
  '<li>以原購買金額為基礎，依單堂課程原價計算已使用堂數，扣除已上課程費用。</li>'+
  '<li>剩餘未使用課程金額，再扣除20%退費手續費。</li>'+
  '<li>最終退款金額以實際計算結果為準，並依相關法令規定辦理。</li></ul>'+
  '<p>退費計算公式</p><p><strong>（原購買金額－已使用堂數 × 單堂原價）× 80%</strong></p></details>'+
  '<p>以上規定是為了讓課程安排及雙方權益更加明確，感謝您的理解與配合。</p>';
const adultGroupTermsVersion='adult-group-v1';
const adultGroupTerms =
  '<details class="ticket-rule"><summary>課程使用期限</summary><ul>'+
  '<li>自首次上課當週起算，須於12週內完成所有課程。</li>'+
  '<li>每堂課1小時，請依約定時段上課。</li>'+
  '<li>逾期未使用之課程，依雙方約定及相關法規辦理。</li>'+
  '</ul></details><details class="ticket-rule"><summary>請假及取消規定</summary><ul>'+
  '<li>如需請假，請至少於上課前24小時告知。</li>'+
  '<li>若於上課當天取消、臨時請假或未出席，將視同已使用一次課程，並扣除一堂課程堂數。</li>'+
  '<li>個別學員請假時，團班照常上課，教練會依各學員的進度安排教學。</li>'+
  '<li>如遇不可抗力或特殊情況，將由雙方另行協調。</li>'+
  '</ul></details><details class="ticket-rule"><summary>退費規定</summary><ul>'+
  '<li>開課後，因個人因素退出，恕不退費。</li></ul></details>'+
  '<p>以上規定是為了讓課程安排及雙方權益更加明確，感謝您的理解與配合。</p>';
const flexibleGroupTerms =
  '<details class="ticket-rule"><summary>課程規定</summary><ul>'+
  '<li>課程採彈性預約制，不綁定固定班別及上課時間。</li>'+
  '<li>開課時段依預約平台公告為準，學員可自行選擇適合的時段。</li>'+
  '<li>不限制每週上課次數，點數足夠且尚有名額即可預約。</li>'+
  '<li>課程不開放指定教練，由本單位統一安排。</li>'+
  '</ul></details><details class="ticket-rule"><summary>請假與取消規定</summary><ul>'+
  '<li>如需更改或取消預約，請至少於課程開始前24小時辦理，該次課程點數將予以返還。</li>'+
  '<li>已確認成班之課程，若未於規定時間內取消、臨時請假或未出席，將照常扣除點數。</li>'+
  '<li>學員若有遲到情形，恕不另行延長上課時間。</li>'+
  '</ul></details><details class="ticket-rule"><summary>退費規定</summary><ol>'+
  '<li>點數使用期限自購買日起算，依各購買方案所載期限為準，請學員自行留意使用期限及剩餘點數。</li>'+
  '<li>契約生效後7日內，且尚未使用任何點數或服務者，得申請全額退費。</li>'+
  '<li>契約生效逾7日或已使用點數及相關服務，因個人因素申請終止契約者，依剩餘點數價值辦理退費，並酌收剩餘價值10%之退費手續費，手續費上限為新臺幣9,000元。</li>'+
  '<li>剩餘點數價值依原購買方案之每點單價計算。</li>'+
  '<li>點數使用期限屆滿後，剩餘點數之處理依適用法規及契約約定辦理。</li>'+
  '<li>若因本單位因素致學員無法於有效期限內使用點數，將協助辦理效期展延或退費。</li>'+
  '<li>退款完成後，已申請退費之點數將自學員帳戶中扣除。</li>'+
  '</ol></details>';
const rentalPackRefundTerms =
  '<details class="ticket-rule"><summary>退費規定</summary><ul>'+
  '<li>以原購買金額為基礎，按已使用次數乘以開放打位原價，扣除已使用的費用。</li>'+
  '<li>剩餘未使用計次券金額，再扣除20%退費手續費。</li>'+
  '<li>最終退款金額以實際計算結果為準，並依相關法令規定辦理。</li></ul>'+
  '<p>退費計算公式</p><p><strong>（原購買金額－已使用次數 × 開放打位原價）× 80%</strong></p></details>';
const rentalMembershipTerms =
  '<details class="ticket-rule"><summary>使用規定</summary><ul>'+
  '<li>開放打位A、開放打位B每小時扣1點，VIP包廂每小時扣3點。</li>'+
  '<li>當期練習時數用完可加購。</li>'+
  '<li>國定假日不適用加購優惠。</li>'+
  '</ul></details><details class="ticket-rule"><summary>預約提醒</summary><ul>'+
  '<li>需事先預約，以1小時為預約單位，可連續預約。</li>'+
  '<li>當月未用完的時數不累積。</li>'+
  '<li>可攜伴，同行朋友每人每小時NT$200。</li>'+
  '</ul></details><details class="ticket-rule"><summary>退費規定</summary><ol>'+
  '<li>會籍生效後7日內，且尚未使用會員服務者，可申請全額退款。</li>'+
  '<li>季繳及年繳會員提前終止會籍，會籍原則上於提出申請當期的下一個會籍月期滿時終止。終止日前，會員仍可依原方案預約及使用每月練習時數。若原會籍先到期，則以原到期日為準。</li>'+
  '<li>退費依原方案月均費用計算。季繳以每月 NT$4,000、年繳以每月 NT$3,800 計算，退還會籍終止後尚未開始的完整月期費用。退費免收手續費，已計入會籍費的練習時數也不另外扣款。</li>'+
  '<li>月繳會員可於下一期扣款前申請停止續繳，並可使用會員權益至當期屆滿。若申請當期提前終止，依適用規定辦理。</li>'+
  '<li>依法可提前解除或終止契約，或另有退費規定者，依適用規定辦理。</li>'+
  '</ol></details>';
const topUpTerms =
    '<details class="ticket-rule"><summary>預約與取消規定</summary><ul>'+
    '<li>預約球位後，若於當日取消或未到場，將扣收包廂費用的 30%。</li>'+
    '<li>於預約日前一天或更早取消，免收取消費。</li></ul></details>'+
    '<details class="ticket-rule"><summary>使用規定</summary><ul>'+
    '<li>儲值金與點數依各會員方案的期限使用。</li>'+
    '<li>效期內的儲值金與點數不得轉讓、兌換現金或與他人合併使用。</li></ul></details>'+
    '<details class="ticket-rule"><summary>退費規定</summary><ul>'+
    '<li>7 天內提出退費申請，應退金額以原儲值金額的 80% 為基礎，再扣除已使用金額。逾 7 天恕不受理。</li>'+
    '<li>退費範圍以實際支付的儲值金為限，贈送點數不列入退費金額。辦理退費另收 NT$300 手續費。</li></ul></details>'+
    '<details class="ticket-rule"><summary>其他規定</summary><ul>'+
    '<li>本公司保有修正、暫停與終止本卡、儲值及課程之權利。</li></ul></details>';
function legacyTopUpCatalog() {
  return '<section><h2>儲值專案</h2><div class="member-grid">'+topUpTickets.map(([id,name,amount,bonus,expiry,price])=>
    '<details class="panel ticket-card"><summary><strong>'+name+'</strong><span>'+money(price)+'</span></summary>'+
    '<dl class="ticket-facts"><div><dt>儲值點數</dt><dd>'+amount+'</dd></div>'+
    '<div><dt>贈送點數</dt><dd>'+bonus.toLocaleString('zh-TW')+' 點</dd></div>'+
    '<div><dt>開放打位A、開放打位B</dt><dd>每小時 '+topUpRates[id]+' 點</dd></div>'+
    '<div><dt>有效期限</dt><dd>'+expiry+'</dd></div></dl>'+
    topUpTerms+rentalPurchaseNotice+'</details>'
  ).join('')+'</div></section>';
}
function ticketCatalog() {
  return ticketGroups.map(([group,rule,items])=>'<section'+(group==='會員方案'?' id="ticket-memberships"':'')+'><h2>'+group+'</h2><div class="member-grid">'+
    items.map(([id,name,amount,deduction,expiry,price])=>{
      const flexible=id.startsWith('flex-');
      const coachLesson=group==='教練課';
      const terms=coachLesson?privateLessonTerms:id==='adult-group'?adultGroupTerms:flexible?flexibleGroupTerms:group==='會員方案'?rentalMembershipTerms:
        '<details class="ticket-rule"><summary>使用規定</summary><ul><li>'+rule+'</li></ul></details>'+rentalPackRefundTerms;
      const intro=coachLesson
        ?'<p><strong>購買課程前，請先透過官方 LINE 諮詢，確認課程安排後，將由教練協助預約。</strong></p>'
        :id==='adult-group'?'<p>'+rule+'</p>':'';
      const facts='<dl class="ticket-facts"><div><dt>扣除額度</dt><dd>'+
        (deduction==='1 小時'?'每小時 1 點／VIP 3 點':deduction)+'</dd></div>'+
        '<div><dt>有效期限</dt><dd>'+expiry+'</dd></div></dl>';
      const membership=group==='會員方案';
      return '<details class="panel ticket-card"><summary><strong>'+name+(membership?'':' '+amount)+'</strong><span>'+money(price)+'</span></summary>'+
      intro+facts+(membership?'<p class="hint membership-ticket-note">備註：包含 '+amount+' 練習時數。</p>':'')+terms+
      (ticketAccount(id)==='rental'?rentalPurchaseNotice:
        '<button type="button" class="primary" data-cart-add="'+id+'">加入購物車</button>')+'</details>';
    }).join('')+'</div></section>').join('');
}
const rentalPurchaseNotice='<p>請直接至 MOONSHOT 櫃檯詢問與購買。</p>';
const paymentMethods=[['transfer','匯款'],['cash','現金'],['ichef','iCHEF']];
const paymentMethodLabel=order=>paymentMethods.find(([id])=>id===order.paymentMethod)?.[1]||'未記錄';
const receivedAmount=order=>order.receivedAmount??order.total;
function paymentSummary(order) {
  if(!order.confirmedAt) return '';
  return '原價 '+money(order.total)+' · 折讓 '+money(order.total-receivedAmount(order))+
    ' · 實收 '+money(receivedAmount(order))+' · '+paymentMethodLabel(order);
}
function orderStatus(order) {
  if(!order.confirmedAt) return '待確認匯款';
  const points=order.issuedPoints?' · 已發放 '+order.issuedPoints+' 點':'';
  const pending=order.pendingItems?.length?' · '+order.pendingItems.map(ticketName).join('、')+'待人工開通':'';
  const lessons=order.issuedLessons?' · 已發放 '+order.issuedLessons+' 堂':'';
  const monthly=order.issuedFlexPoints&&order.ids.includes('flex-monthly');
  const issuedFlexPoints=(order.issuedFlexPoints??0)-(monthly?72:0);
  const flexible=(monthly?' · 已發放彈性團班月費方案 8 堂':'')+
    (issuedFlexPoints?' · 已發放彈性團班 '+issuedFlexPoints+' 點':'');
  const topUp=order.topUpCredits?.length?' · 儲值已開通':'';
  return '已收款'+points+lessons+flexible+topUp+pending;
}
function checkoutPaymentDetails() {
  return '<div class="checkout-payment"><h3>付款方式</h3><dl class="ticket-facts">'+
    '<div><dt>匯款</dt><dd><ul class="bank-details">'+
    '<li>銀行｜玉山銀行（808）</li><li>分行｜佳里分行</li>'+
    '<li>帳號｜0428-979-066999</li></ul>'+
    '<p>匯款完成後，請透過官方 LINE 傳送匯款截圖，或提供付款帳號後 5 碼，供櫃檯核對。</p></dd></div>'+
    '<div><dt>現金</dt><dd>請到現場櫃檯付款，並告知會員姓名及訂單。</dd></div></dl>'+
    '<p class="hint">櫃檯確認收款並發放後，可到「我的帳戶」查看課卡、點數或球位方案。</p></div>';
}
function checkoutTerms() {
  const sections=[];
  if(needsPrivateTerms(cart)) sections.push([privateLessonTermsVersion,'個人課使用須知',privateLessonTerms]);
  if(cart.includes('adult-group')) sections.push([adultGroupTermsVersion,'成人團班課程使用須知',adultGroupTerms]);
  if(cart.some(id=>id.startsWith('flex-'))) sections.push(['flex-group-v1','彈性團班使用須知',flexibleGroupTerms]);
  if(cart.some(id=>membershipTicketIds.has(id))) sections.push(['rental-membership-v1','月繳／季繳／年繳會員方案使用須知',rentalMembershipTerms]);
  if(cart.some(id=>id.startsWith('top-up-'))) sections.push(['top-up-v1','儲值會員使用須知',topUpTerms]);
  return sections;
}
const allCheckoutTermsAccepted=()=>checkoutTerms().every(([version])=>acceptedCheckoutTerms.has(version));
function cartContent() {
  const total=cart.reduce((sum,id)=>sum+(ticketsById.get(id)?.[5]||0),0);
  const canCheckout=cart.every(id=>ticketsById.has(id)&&ticketAccount(id)==='courses');
  const agreement=checkoutTerms().map(([version,title,terms])=>
    '<section class="checkout-terms"><h3>'+title+'</h3>'+terms+
    '<p><label><input type="checkbox" data-checkout-terms="'+version+'" style="width:auto"'+
    (acceptedCheckoutTerms.has(version)?' checked':'')+'> 我已閱讀並同意'+title+'</label></p></section>'
  ).join('');
  const submitted=state.checkoutOrders.find(order=>order.id===submittedOrderId&&order.member===demoMember);
  const receipt=submitted?'<section class="panel" id="checkout-receipt" tabindex="-1">'+
    '<h2>訂單已送出</h2><p>訂單 '+submitted.id.slice(0,8).toUpperCase()+' · '+money(submitted.total)+
    ' · '+(submitted.confirmedAt?orderStatus(submitted):'待確認付款')+'</p>'+
    (submitted.confirmedAt?'':'<a href="#submitted-order">查看付款方式</a>')+'</section>':'';
  return receipt+'<section class="panel"><h2>結帳明細</h2>'+
    (cart.length?cart.map(id=>'<div class="cart-row"><strong>'+ticketName(id)+'</strong><div>'+
      (ticketsById.has(id)?money(ticketsById.get(id)[5]):'舊版票券，請重新選購')+
      ' <button type="button" data-cart-remove="'+id+'">移除</button></div></div>').join('')+
      (canCheckout?'<p><strong>合計 '+money(total)+'</strong></p>'+checkoutPaymentDetails()+agreement+'<button type="button" class="primary" data-checkout'+
        (!allCheckoutTermsAccepted()?' disabled':'')+'>送出試用訂單</button>':rentalPurchaseNotice+'<p>請先移除購物車中的球位商品或舊版票券。</p>'):
      '<p>購物車目前是空的。</p>'+memberAction('查看票卡','tickets'))+'</section>'+
    (state.checkoutOrders.some(order=>order.member===demoMember)?'<section class="panel"><h2>試用訂單</h2>'+state.checkoutOrders.filter(order=>order.member===demoMember).reverse().map(order=>{
      const ids=Array.isArray(order)?order:order.ids;
      return '<div class="row"'+(order.id===submittedOrderId&&submitted?' id="submitted-order"':'')+'><p>'+ids.map(ticketName).join('、')+
        (Array.isArray(order)?'':' · '+money(order.total))+' · '+(order.confirmedAt?orderStatus(order):'待確認付款')+'</p>'+
        (order.confirmedAt?'<p>'+paymentSummary(order)+'</p>':
          checkoutPaymentDetails())+'</div>';
    }).join('')+'</section>':'');
}
state.checkoutOrders ??= [];
const coachProfiles = [
  {
    name:'蔡叢宇',
    credentials:[
      '中華民國高爾夫協會A級教練證',
      '台灣TPGA職業高爾夫 職業選手',
      'UNIGO認證A級專業教練',
      'TRACKMAN認證教練',
      'TPI高爾夫認證',
      '國立體育大學生物力學與動作診斷 碩士',
      '前國家代表隊選手'
    ]
  },
  {
    name:'黃震宇',
    credentials:[
      '中華民國高爾夫協會A級教練證',
      '中華民國高爾夫協會C級教練證',
      'UNIGO認證A級專業教練',
      'TRACKMAN認證教練',
      'TPI高爾夫認證'
    ]
  },
  {
    name:'Lenna',
    credentials:[
      '中華民國高爾夫協會C級教練證',
      'UNIGO認證C級專業教練',
      'TPI高爾夫認證',
      '體適能C級教練'
    ]
  }
];
const memberAction=(label,page)=>'<button type="button" data-member-page="'+page+'">'+label+'</button>';
function courseExpiry(order,id) {
  if(id==='adult-group') {
    if(!order.adultFirstClass) return null;
    const weekday=new Date(at(order.adultFirstClass,12)).getUTCDay();
    return shiftDate(order.adultFirstClass,83-(weekday+6)%7);
  }
  const start=order.confirmedAt.slice(0,10);
  if(id.startsWith('flex-')) return shiftDate(start,parseInt(ticketsById.get(id)[4],10)-1);
  return calendarMonthsAfter(start,6);
}
function calendarMonthsAfter(start,months) {
  const first=new Date(Date.UTC(Number(start.slice(0,4)),Number(start.slice(5,7))-1+months,1));
  const lastDay=new Date(Date.UTC(first.getUTCFullYear(),first.getUTCMonth()+1,0)).getUTCDate();
  first.setUTCDate(Math.min(Number(start.slice(8,10)),lastDay));
  return first.toISOString().slice(0,10);
}
const memberCoachLabel=item=>item.kind==='彈性團班'?'不指定教練':coaches[item.coach];
function upcomingCoursesContent() {
  const now=Date.now();
  const sessions=state.items
    .filter(item=>!item.cancelledAt&&isClass(item.kind)&&item.students?.includes(demoMember)&&at(item.date,item.start)>now)
    .sort((a,b)=>a.date.localeCompare(b.date)||a.start-b.start);
  return '<section class="panel" id="member-upcoming-courses"><h2>已預約課程</h2>'+
    (sessions.length?sessions.map(item=>'<div class="row"><strong>'+bookingKindLabel(item.kind)+'</strong>'+
      '<p><time datetime="'+item.date+'T'+clock(item.start)+':00+08:00">'+item.date+' '+clock(item.start)+'</time>–'+clock(item.end)+'</p>'+
      '<p>'+memberCoachLabel(item)+' · '+courts[item.court]+'</p></div>').join(''):'<p>目前沒有即將上課的預約。</p>')+'</section>';
}
function bookingStatus(item,now) {
  if(item.cancelledAt) return '已取消';
  if(at(item.date,item.end)<=now) return '時段已結束';
  return at(item.date,item.start)<=now?'進行中':'即將開始';
}
function bookingSnapshotText(item) {
  if(!item) return '—';
  return bookingKindLabel(item.kind)+' · '+item.date+' '+clock(item.start)+'–'+clock(item.end)+' · '+courts[item.court];
}
function bookingSnapshotMembers(item) {
  if(!item) return [];
  return item.kind==='場租'?[item.member]:item.students??[];
}
function ticketUsage(item,member) {
  return item?.kind==='場租'&&(!item.payment||item.payment==='ticket')&&
    (member===undefined||item.member===member)?originalCost(item)-(item.refundedPoints??0):0;
}
function ticketChangeText(change) {
  return change<0?'扣 '+(-change)+' 點':change>0?'退回 '+change+' 點':'無計次券點數異動';
}
function memberBookingChanges(rental,member) {
  const matches=item=>item&&(item.kind==='場租')===rental&&bookingSnapshotMembers(item).includes(member);
  const changes=(state.bookingHistory??[]).filter(event=>matches(event.before)||matches(event.after)).reverse();
  if(!changes.length) return '';
  return '<details class="ticket-rule"><summary>查看逐筆異動（'+changes.length+' 筆）</summary>'+
    changes.map(({at:stamp,action,before,after})=>{
      const old=matches(before)?before:null;
      const next=matches(after)?after:null;
      const delta=ticketUsage(old,member)-ticketUsage(next,member);
      return '<div class="row"><strong>'+action+'</strong><p>'+stamp.slice(0,19).replace('T',' ')+
        (rental?' · '+ticketChangeText(delta):'')+'</p>'+
        (old?'<p>異動前 '+bookingSnapshotText(old)+'</p>':'')+
        (next?'<p>異動後 '+bookingSnapshotText(next)+'</p>':'')+'</div>';
    }).join('')+'</details>';
}
function memberBookingHistory(rental, member=demoMember) {
  const now=Date.now();
  const bookings=state.items.flatMap(item=>{
    if(rental) return item.kind==='場租'&&item.member===member?[item]:[];
    if(item.kind==='彈性團班') return (item.flexEnrollments||[])
      .filter(entry=>entry.member===member).map(entry=>({...item,cancelledAt:entry.cancelledAt,refundedPoints:entry.returnedPoints}));
    const absence=item.groupAbsences?.find(entry=>entry.member===member);
    if(absence) return [{...item,...absence}];
    return isClass(item.kind)&&item.students?.includes(member)?[item]:[];
  }).sort((a,b)=>b.date.localeCompare(a.date)||b.start-a.start);
  const cancelled=bookings.filter(item=>item.cancelledAt).length;
  return '<section class="panel"'+(role()==='member'?' id="member-booking-history"':'')+'><h2>'+(rental?'球位預約紀錄':'課程預約紀錄')+'</h2>'+
    '<p>共 '+bookings.length+' 筆 · 含取消 '+cancelled+' 筆</p>'+
    (bookings.length?bookings.map(item=>{
      const cancellationResult=item.cancellationReason==='未成班'?'未成班 · 退回 '+item.refundedPoints+' 點':
        item.chargedLessons!==undefined?(item.chargedLessons?'請假 · 已扣 1 堂':'請假 · 未扣堂'):
        item.refundedPoints?'退回 '+item.refundedPoints+' 點':'未退點';
      const cancellation=item.cancelledAt?
        '<p>取消時間 '+item.cancelledAt.replace('T',' ').slice(0,16)+' · ' +cancellationResult+'</p>':'';
      return '<div class="row"><strong>'+bookingKindLabel(item.kind)+' · '+bookingStatus(item,now)+'</strong>'+
        '<p>'+item.date+' '+clock(item.start)+'–'+clock(item.end)+' · '+courts[item.court]+
        (isClass(item.kind)?' · '+memberCoachLabel(item):'')+'</p>'+
        (item.kind==='場租'?'<p>原扣 '+originalCost(item)+' 點</p>':'')+cancellation+'</div>';
    }).join('') :'<p>目前沒有預約紀錄。</p>')+memberBookingChanges(rental,member)+'</section>';
}
function flexiblePointBalance(member) {
  const monthlyOrders=state.checkoutOrders.filter(order=>order.member===member&&order.courseIssuedAt&&order.ids.includes('flex-monthly'));
  const usedMonthly=state.items.flatMap(item=>item.flexEnrollments??[])
    .filter(entry=>entry.member===member&&!entry.returnedPoints)
    .flatMap(entry=>entry.allocations)
    .filter(([,product])=>product==='flex-monthly').length;
  return (state.flexPoints?.[member]??0)-9*(monthlyOrders.length*8-usedMonthly);
}
function courseExpiryContent(member=demoMember) {
  const today=taipei(new Date());
  const cards=state.checkoutOrders.filter(order=>order.courseIssuedAt&&(order.member===member||order.pairRecipient===member))
    .flatMap(order=>(order.member===member?order.ids.filter(id=>/^(private-|pair-|flex-|adult-group$)/.test(id)):
      order.pairIssuedProducts??[]).map(id=>{
      const expiry=courseExpiry(order,id);
      let label='待起算，從首次上課當週起算 84 天';
      if(expiry) {
        const remaining=(at(expiry,0)-at(today,0))/86400000;
        label=(id==='adult-group'&&order.adultFirstClass>today?'預計可使用至 ':'可使用至 ')+expiry+' · '+(remaining<0?'已到期':remaining===0?'今日到期':'距到期還有 '+remaining+' 天');
      }
      const monthly = id==='flex-monthly'
        ? '<p>剩餘 '+(8-state.items.flatMap(item=>item.flexEnrollments??[])
          .filter(entry=>entry.member===member&&!entry.returnedPoints)
          .flatMap(entry=>entry.allocations)
          .filter(([orderId,product])=>orderId===order.id&&product===id).length)+' 堂</p>' : '';
      return '<div class="row"><strong>'+ticketName(id)+'</strong><p>'+label+'</p>'+monthly+'</div>';
    }));
  return '<section class="panel"><h2>'+(role()==='member'?'我的課卡效期':'課卡效期')+'</h2>'+(cards.join('')||'<p>目前沒有已發放的課卡。</p>')+'</section>';
}
function publicClassCard(item) {
  const future=at(item.date,item.start)>Date.now();
  let controls='';
  if(item.kind==='彈性團班') {
    const enrolled=item.students.includes(demoMember);
    const remaining=Math.max(0,Math.min(item.capacity,4)-item.students.length);
    controls='<p>剩餘 '+remaining+' / '+Math.min(item.capacity,4)+' 位 · 每次扣 9 點</p>';
    if(future&&memberSignedIn&&enrolled) {
      const refund=at(item.date,item.start)-Date.now()>=86400000;
      controls+='<button type="button" data-flex-cancel="'+item.id+'">'+(refund?'取消並退回額度':'取消預約（不退回額度）')+'</button>';
    } else if(future&&remaining>0) {
      controls+=memberSignedIn?'<button class="primary" type="button" data-flex-book="'+item.id+'">預約彈性團班</button>':
        memberAction('登入後預約','account');
    } else controls+='<p>'+(future?'已額滿':'已截止')+'</p>';
  }
  return '<article class="daily-class"><div class="class-time">'+clock(item.start)+'<span>'+clock(item.end)+'</span></div>'+
    '<div><h3>'+bookingKindLabel(item.kind)+'</h3><p>'+memberCoachLabel(item)+' · '+courts[item.court]+'</p>'+controls+'</div></article>';
}
function rentalCreditsContent(member=demoMember) {
  const orders=state.checkoutOrders
    .filter(order=>order.member===member&&order.issuedPoints>0)
    .sort((a,b)=>b.createdAt.localeCompare(a.createdAt)||b.confirmedAt.localeCompare(a.confirmedAt));
  const spent=state.items.filter(item=>item.kind==='場租'&&item.member===member&&
    (!item.payment||item.payment==='ticket')).reduce((sum,item)=>
      sum+originalCost(item)-(item.refundedPoints??0),0);
  const issued=orders.reduce((sum,order)=>sum+order.issuedPoints,0);
  const unrecorded=state.points[member]+spent-issued;
  const rows=orders.flatMap(order=>{
    const purchase=order.createdAt.slice(0,10);
    const receipt=order.confirmedAt.slice(0,16).replace('T',' ');
    const expiry=calendarMonthsAfter(order.confirmedAt.slice(0,10),12);
    return order.ids.filter(id=>id.startsWith('rental-')).map(id=>
      '<div class="row"><strong>'+ticketName(id)+' · 入帳 '+parseInt(ticketsById.get(id)[2],10)+' 點</strong>'+
      '<p>下單日期 '+purchase+' · 訂單 '+order.id.slice(0,8).toUpperCase()+'</p>'+
      '<p>入帳 '+receipt+' · 方案效期至 '+expiry+'</p></div>');
  });
  if(unrecorded>0) rows.push('<div class="row"><strong>原有或人工補入點數 · '+unrecorded+' 點</strong>'+
    '<p>無對應的購買訂單。</p></div>');
  return '<section class="panel"'+(role()==='member'?' id="rental-credit-history"':'')+'><h2>計次券購買與入帳紀錄</h2>'+
    (rows.join('')||'<p>目前沒有計次券入帳紀錄。</p>')+'</section>';
}
let accountSection='';
function accountDashboard() {
  const tile=(id,label)=>'<button type="button" class="account-tile" data-account-section="'+id+'" aria-pressed="'+
    (accountSection===id)+'" aria-controls="account-detail">'+label+'</button>';
  const sections={
    classes:()=>upcomingCoursesContent()+memberBookingHistory(false),
    cards:()=>'<section class="panel"><h2>課卡餘額</h2><p>課程剩餘 '+state.lessons[demoMember]+
      ' 堂</p><p>彈性團班剩餘 '+flexiblePointBalance(demoMember)+' 點</p></section>'+courseExpiryContent(),
    bookings:()=>memberBookingHistory(true),
    rental:()=>'<section class="panel"><h2>球位方案與點數</h2><p>計次券餘額 '+state.points[demoMember]+
      ' 點</p><p>'+membershipLabel(demoMember)+'</p></section>'+rentalCreditsContent()+topUpAccountContent(demoMember)
  };
  return '<div class="account-grid">'+
    '<section class="account-group"><h2>課程</h2>'+tile('classes','已預約課程')+tile('cards','課卡與點數')+'</section>'+
    '<section class="account-group"><h2>球位</h2>'+tile('bookings','球位預約紀錄')+tile('rental','球位方案與點數')+'</section></div>'+
    '<div id="account-detail"'+(accountSection?'':' hidden')+'>'+(sections[accountSection]?.()||'')+'</div>';
}
function tomorrowReservations() {
  const date=shiftDate(taipei(new Date()),1);
  const byMember=new Map();
  const reservations=state.items.filter(item=>item.date===date&&!item.cancelledAt)
    .sort((a,b)=>a.start-b.start);
  for(const item of reservations) {
    const recipients=item.kind==='場租'?[item.member]:isClass(item.kind)?item.students??[]:[];
    for(const member of new Set(recipients)) {
      if(!members[member]) continue;
      if(!byMember.has(member)) byMember.set(member,[]);
      byMember.get(member).push(item);
    }
  }
  return {date,byMember};
}
function reminderLines(reservations) {
  return reservations.map(item=>clock(item.start)+'–'+clock(item.end)+' '+bookingKindLabel(item.kind)+
    '｜'+courts[item.court]+(isClass(item.kind)?'｜'+memberCoachLabel(item):''));
}
function reminderGroups(reservations) {
  return Object.entries(Object.groupBy(reservations,item=>item.kind==='場租'?'MOONSHOT':'UNIGO'));
}
function memberReminderContent() {
  const {date,byMember}=tomorrowReservations();
  const reservations=byMember.get(demoMember);
  if(!reservations?.length) return '';
  return '<section class="panel"><h2>明日預約提醒</h2><p>'+date+'</p>'+
    reminderGroups(reservations).map(([brand,items])=>'<h3>'+brand+'</h3><ul>'+
      reminderLines(items).map(line=>'<li>'+line+'</li>').join('')+'</ul>').join('')+'</section>';
}
function renderReminders() {
  const {date,byMember}=tomorrowReservations();
  get('staff-reminders').innerHTML='<h2>'+date+' 的提醒名單</h2>'+
    '<p>可複製下方訊息，從官方 LINE 傳給對應會員。</p>'+
    (byMember.size?[...byMember].flatMap(([member,reservations])=>reminderGroups(reservations).map(([brand,items])=>{
      const message=members[member]+'您好，提醒您明天（'+date+'）在 '+brand+' 有以下預約：\n'+
        reminderLines(items).join('\n');
      return '<div class="row"><label>'+members[member]+' · '+brand+
        '<textarea readonly rows="'+(items.length+2)+'">'+message+'</textarea></label></div>';
    })).join(''):'<p>明天沒有需要提醒的預約。</p>');
}
function renderMember() {
  const active=role()==='member';
  const front=get('member-front');
  get('member-nav').hidden=!active;
  get('booking-layout').hidden=active&&(memberPage!=='booking'||memberBooking!=='rental');
  front.hidden=!active;
  document.body.classList.toggle('member-view',active);
  if(!active) return;
  get('account-label').textContent=memberSignedIn?'我的帳戶':'登入';
  get('member-nav').querySelectorAll('button').forEach(button=>{
    if(button.dataset.memberPage===memberPage) button.setAttribute('aria-current','page');
    else button.removeAttribute('aria-current');
  });
  get('title').textContent={home:'UNIGO X MOONSHOT',tickets:'票卡',booking:'預約',cart:'購物車',account:memberSignedIn?'我的帳戶':'會員登入'}[memberPage];
  get('subtitle').textContent='';
  let content='';
  if(memberPage==='home') {
    content='<section class="panel member-intro"><div><h2>預約球位與教練課</h2><p>找場地、查課表，選擇適合你的票卡。</p></div><div class="member-actions">'+
      memberAction('查看課程','booking')+(memberSignedIn?'':'<button type="button" class="primary" data-register>會員註冊</button>')+
      '</div></section><section><h2>授課師資</h2><div class="member-grid coaches">'+coachProfiles.map(({name,credentials})=>
        '<details class="panel coach-card"><summary class="coach-heading"><strong>'+name+'</strong></summary>'+
        '<ul>'+credentials.map(credential=>'<li>'+credential+'</li>').join('')+'</ul></details>').join('')+
      '</div></section><section><h2>課程</h2><div class="member-grid">'+courseTypes.map(product=>'<article class="panel"><h3>'+product.name.replace('票卡','')+'</h3><p>'+product.rule+'</p></article>').join('')+'</div></section>';
  } else if(memberPage==='tickets') {
    content=ticketCatalog()+legacyTopUpCatalog();
  } else if(memberPage==='booking') {
    content='<div class="member-switch"><button type="button" data-booking-mode="classes" aria-pressed="'+(memberBooking==='classes')+'">每日課程</button><button type="button" data-booking-mode="rental" aria-pressed="'+(memberBooking==='rental')+'">預約球位</button></div>';
    if(memberBooking==='classes') {
      const sessions=state.items.filter(item=>!item.cancelledAt&&isGroup(item.kind)&&item.date===classDate).sort((a,b)=>a.start-b.start);
      content+='<section class="panel"><div class="class-header"><h2>每日開課</h2><label>課程日期 <input type="date" id="class-date" value="'+classDate+'"></label></div>'+
        (sessions.length?sessions.map(publicClassCard).join(''):'<p>這一天沒有公開課程。</p>')+
        '<p class="hint">彈性團班可直接預約，每次使用月費方案 1 堂或扣 9 點。固定團班與個人課請透過官方 LINE 詢問。</p></section>';
    }
  } else if(memberPage==='cart') {
    content=cartContent();
  } else {
    content='<section class="panel">'+(memberSignedIn?'<div class="account-header"><h2>'+members[demoMember]+'</h2><button type="button" data-demo-logout>登出</button></div>':
      '<h2>試用登入</h2><p>可用示範帳戶體驗。請勿輸入正式會員資料。</p><div class="member-actions"><button type="button" class="primary" data-demo-login>登入示範帳戶</button><button type="button" data-register>會員註冊</button></div>')+
      '<div id="demo-registration" hidden><h3>註冊試用帳戶</h3><p>建立此瀏覽器專用的試用身分。</p><button type="button" data-demo-login>建立試用帳戶</button></div></section>';
    if(memberSignedIn) content+=accountDashboard();
    content+='<iframe loading="lazy" title="櫃檯登入與會員查詢" src="/desk/lookup" style="display:block;width:100%;height:650px;border:0"></iframe>';
  }
  const reminder=memberSignedIn&&(memberPage==='home'||memberPage==='account')?memberReminderContent():'';
  front.innerHTML='<p class="member-feedback'+(memberMessageIsError?' is-error':'')+'" role="'+(memberMessageIsError?'alert':'status')+'">'+escapeHtml(memberMessage)+'</p>'+reminder+content;
}
document.addEventListener('click',async event=>{
  if(role()!=='member') return;
  const button=event.target.closest('button');
  if(!button) return;
  const {memberPage:page,bookingMode,register,cartAdd,cartRemove,checkout,demoLogin,demoLogout,flexBook,flexCancel,accountSection:nextSection}=button.dataset;
  if(flexBook||flexCancel||checkout!==undefined) {
    if(pending) return;
    if(revision<0) {
      memberMessageIsError=true;
      memberMessage='目前無法連線到預約資料庫，請稍後再試。';
      renderMember();
      return;
    }
  }
  memberMessage='';
  memberMessageIsError=false;
  if(flexBook||flexCancel) {
    if(!memberSignedIn) return;
    const ok=await sharedAction(flexBook?'/api/flex/book':'/api/flex/cancel',{id:flexBook||flexCancel,member:demoMember});
    memberMessageIsError=!ok;
    memberMessage=ok?(flexBook?'彈性團班預約成功。':'已取消彈性團班預約。'):get('status').textContent;
    announce('');
    renderMember();
    if(!ok) get('member-front').querySelector('.member-feedback').scrollIntoView({block:'nearest'});
    return;
  }
  if(nextSection&&memberSignedIn) {
    accountSection=accountSection===nextSection?'':nextSection;
    renderMember();
    get('member-front').querySelector('[data-account-section="'+nextSection+'"]')?.focus();
    return;
  }
  if(page) {
    if(page==='account'&&memberPage!=='account') accountSection='';
    memberPage=page;
  }
  else if(bookingMode) memberBooking=bookingMode;
  else if(register!==undefined) {
    memberPage='account';
    refresh();
    get('demo-registration').hidden=false;
    return;
  } else if(cartAdd&&ticketsById.has(cartAdd)&&ticketAccount(cartAdd)==='courses') {
    if(pending) return;
    if(!cart.includes(cartAdd)) {
      cart.push(cartAdd);
      acceptedCheckoutTerms.clear();
      orderDraft=undefined;
    }
    memberPage='cart';
    memberMessage='票卡已加入購物車。';
  } else if(cartRemove) {
    if(pending) return;
    cart=cart.filter(id=>id!==cartRemove);
    acceptedCheckoutTerms.clear();
    orderDraft=undefined;
  }
  else if(checkout!==undefined&&cart.length&&cart.every(id=>ticketsById.has(id)&&ticketAccount(id)==='courses')) {
    if(!allCheckoutTermsAccepted()) return;
    const termsVersion=needsPrivateTerms(cart)?privateLessonTermsVersion:undefined;
    const adultTermsVersion=cart.includes('adult-group')?adultGroupTermsVersion:undefined;
    orderDraft ??= crypto.randomUUID();
    button.disabled=true;
    button.textContent='訂單送出中…';
    if(!await sharedAction('/api/orders',{id:orderDraft,ids:cart,member:demoMember,termsVersion,adultTermsVersion,
      acceptedTermsVersions:checkoutTerms().map(([version])=>version)})) return;
    submittedOrderId=orderDraft;
    orderDraft=undefined;
    cart=[];
    acceptedCheckoutTerms.clear();
    memberPage='cart';
  } else if(demoLogin!==undefined) memberSignedIn=true;
  else if(demoLogout!==undefined) {memberSignedIn=false; accountSection='';}
  else return;
  sessionStorage.setItem('unigo-cart',JSON.stringify(cart));
  sessionStorage.setItem('unigo-signed-in',String(memberSignedIn));
  announce('');
  refresh();
  if(button.hasAttribute('data-show-memberships')) get('ticket-memberships').scrollIntoView();
  else if(checkout!==undefined) {
    get('checkout-receipt')?.focus({preventScroll:true});
    get('checkout-receipt')?.scrollIntoView({block:'start'});
  } else if(page||cartAdd) window.scrollTo(0,0);
});
get('member-front').addEventListener('change',event=>{
  const termsVersion=event.target.dataset.checkoutTerms;
  if(termsVersion) {
    if(event.target.checked) acceptedCheckoutTerms.add(termsVersion);
    else acceptedCheckoutTerms.delete(termsVersion);
    const submit=get('member-front').querySelector('[data-checkout]');
    if(submit) submit.disabled=pending||!allCheckoutTermsAccepted();
    return;
  }
  if(event.target.id!=='class-date'||!event.target.value) return;
  classDate=event.target.value;
  renderMember();
});
const isGroup = kind => kind==='團體課'||kind==='彈性團班';
const isClass = kind => kind==='一對一'||kind==='一對二'||isGroup(kind);
const role = () => get('role').value;
// Numeric member IDs remain stable for historical bookings.
const signedInDesk = get('staff-member-lookup').dataset.deskSession==='active';
const selectableMembers = signedInDesk ? [] : members;
const options = (list, value) => list.map(([id,name,disabled]) => '<option value="'+id+'"'+(String(id)===String(value)?' selected':'')+(disabled?' disabled':'')+'>'+name+'</option>').join('');
const indexed = list => list.map((name,id)=>[id,name]);
const select = (label,name,list,value) => '<label>'+label+'<select name="'+name+'">'+options(list,value)+'</select></label>';
function canEditBooking(item, mode) {
  if(item.registryStudents?.length) return false;
  if(item.registryMember) return false;
  const ownPrivateLesson=mode==='coach'&&item.coach===view.coach&&
    (item.kind==='一對一'||item.kind==='一對二');
  return !item.cancelledAt&&at(item.date,item.start)>Date.now()&&(mode==='desk'||ownPrivateLesson);
}
function collision(date,court,start,end,coach) {
  const mode=role();
  const creatingPause=mode==='desk'&&view.kind===publicPauseKind;
  return state.items.some(item=>{
    if(item.cancelledAt||item.id===editId||item.date!==date||start>=item.end||end<=item.start) return false;
    if(creatingPause) return item.kind===publicPauseKind&&item.court===court;
    if(item.kind===publicPauseKind) return mode==='member'&&item.court===court;
    return item.court===court||(coach!==undefined&&item.coach===coach);
  });
}
function rentalMemberPicker() {
  return '<details class="wide" data-rental-member-picker><summary>會員：'+
    escapeHtml((editId?members:selectableMembers)[view.member]||'選擇會員')+'</summary>'+
    '<label>搜尋會員<input type="search" data-rental-member-search maxlength="80" placeholder="姓名、暱稱或手機"></label>'+
    '<div class="member-actions" data-rental-member-results></div></details>';
}
let rentalMemberSearchTimer;
let registryRentalDraft;
function searchRentalMembers(input) {
  clearTimeout(rentalMemberSearchTimer);
  const list=input.closest('details').querySelector('[data-rental-member-results]');
  const query=input.value.trim();
  list.replaceChildren();
  function addChoice(label,choose) {
    const button=document.createElement('button');
    button.type='button';
    button.textContent=label;
    button.addEventListener('click',choose);
    list.append(button);
  }
  selectableMembers.forEach((name,id)=>{
    if(!name.includes(query)) return;
    addChoice(name,()=>{
      view.member=id;
      view.payment='ticket';
      refresh();
    });
  });
  if(get('staff-member-lookup').dataset.deskSession!=='active') return;
  const status=document.createElement('p');
  status.className='hint';
  status.role='status';
  list.append(status);
  if(query.length<2) {
    status.textContent='輸入至少 2 個字元，可查詢會員名單。';
    return;
  }
  status.textContent='查詢中…';
  rentalMemberSearchTimer=setTimeout(async ()=>{
    try {
      const response=await fetch('/desk/members',{
        method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({query})
      });
      if(!list.isConnected||input.value.trim()!==query) return;
      if(response.status===401) {
        location.replace('/desk/lookup');
        return;
      }
      if(!response.ok) throw new Error();
      const records=await response.json();
      if(!list.isConnected||input.value.trim()!==query) return;
      status.textContent=records.length?'':'會員名單沒有符合的資料。';
      for(const record of records) {
        addChoice([record.name,record.nickname,record.phone].filter(Boolean).join(' · '),()=>{
          registryRentalDraft={phone:record.phone,date:view.date,court:view.court,start:view.start,hours:view.duration};
          get('member-lookup-search').value=query;
          registrySearch={query,token:'desk',records,message:''};
          selectedRegistryPhone=record.phone;
          lookupMember=undefined;
          staffPage='member-lookup';
          refresh();
          get('member-lookup-detail').scrollIntoView({block:'nearest'});
        });
      }
    } catch {
      if(list.isConnected&&input.value.trim()===query) status.textContent='會員查詢暫時無法完成。';
    }
  },250);
}
function studentPicker() {
  return '<fieldset class="wide student-picker"><legend>學員</legend>'+
    '<label>搜尋學員姓名<input type="search" data-student-search placeholder="輸入姓名或姓氏"></label>'+
    '<p class="hint" data-student-selection></p><div class="student-options">'+selectableMembers.map((name,id)=>
      '<label data-student-option="'+id+'"><input type="checkbox" name="students" value="'+id+'"'+
      (view.students.includes(id)?' checked':'')+'> '+name+'</label>').join('')+
    '</div><p class="hint" data-no-students hidden>查無符合的學員。</p></fieldset>';
}
function updateStudentPicker() {
  const picker=get('form').querySelector('.student-picker');
  if(!picker) return;
  const query=studentQuery.trim();
  let matches=0;
  picker.querySelectorAll('[data-student-option]').forEach(label=>{
    const id=Number(label.dataset.studentOption);
    const matchesQuery=members[id].includes(query);
    if(matchesQuery) matches++;
    label.hidden=!matchesQuery&&!view.students.includes(id);
  });
  picker.querySelector('[data-no-students]').hidden=matches>0;
  picker.querySelector('[data-student-selection]').textContent=view.students.length?
    '已選 '+view.students.length+' 位：'+view.students.map(id=>members[id]).join('、'):'尚未選擇學員';
}
function dayBlockStart(date) {
  const now=Date.now();
  return Array.from({length:24},(_,hour)=>hour).find(hour=>at(date,hour)>now);
}
function refresh() {
  renderedDay=taipei(new Date());
  const mode=role();
  const canScheduleStudents=mode==='desk'&&signedInDesk;
  if(canScheduleStudents&&!editId&&isClass(view.kind)) view.kind='場租';
  const kind=mode==='member'?'場租':view.kind;
  const lesson=isClass(kind);
  const memberMode=mode==='member';
  get('demo-member-picker').hidden=!memberMode;
  get('order-link').hidden=mode!=='desk';
  get('reminders-link').hidden=mode!=='desk';
  get('staff-reminders').hidden=mode!=='desk'||staffPage!=='reminders';
  if(!get('staff-reminders').hidden) renderReminders();
  get('reports-link').hidden=mode!=='desk';
  get('staff-reports').hidden=mode!=='desk'||staffPage!=='reports';
  if(!get('staff-reports').hidden) renderReports();
  get('staff-orders').hidden=mode!=='desk'||staffPage!=='orders';
  if(!get('staff-orders').hidden) renderOrders();
  const bookingSections=get('booking-sections');
  bookingSections.hidden=!canScheduleStudents||!['booking','student-scheduling'].includes(staffPage);
  bookingSections.querySelectorAll('[data-page]').forEach(button=>{
    button.setAttribute('aria-pressed',String(button.dataset.page===staffPage));
  });
  get('student-scheduling-link').hidden=!canScheduleStudents;
  const scheduling=get('student-scheduling');
  scheduling.hidden=!canScheduleStudents||staffPage!=='student-scheduling';
  if(!scheduling.hidden) {
    const frame=scheduling.querySelector('iframe');
    if(!frame.hasAttribute('src')) frame.src='/desk/student-scheduling';
  }
  get('member-lookup-link').hidden=mode!=='desk';
  get('staff-member-lookup').hidden=mode!=='desk'||staffPage!=='member-lookup';
  if(!get('staff-member-lookup').hidden) renderMemberLookup();
  const menu=get('staff-menu');
  menu.hidden=memberMode;
  get('workspace').classList.toggle('staff',!memberMode);
  get('booking-link').textContent=mode==='coach'?'排課與扣堂':'預約管理';
  get('wallet-group').textContent=mode==='coach'?'教練設定':'會員管理';
  get('wallet-link').textContent=mode==='coach'?'可上課時間':'會員方案';
  menu.querySelectorAll('[data-page]').forEach(button=>{
    if(button.dataset.page===staffPage) button.setAttribute('aria-current','page');
    else button.removeAttribute('aria-current');
  });
  get('booking-panel').hidden=!memberMode&&staffPage!=='booking';
  get('schedule-panel').hidden=get('booking-panel').hidden;
  get('wallet').hidden=!memberMode&&staffPage!=='wallet';
  get('workspace').dataset.page=memberMode?'member':staffPage;
  get('title').textContent=memberMode?'預約球位':
    staffPage==='calendar'?'場地行事曆':staffPage==='booking'?get('booking-link').textContent:staffPage==='orders'?'訂單管理':staffPage==='reports'?'報表':staffPage==='reminders'?'明日預約提醒':staffPage==='member-lookup'?'會員查詢':staffPage==='student-scheduling'?'預約管理':get('wallet-link').textContent;
  get('subtitle').textContent=memberMode?'選擇場地與時段，可用計次券或有效的會員方案預約。':'';
  get('form-title').textContent=editId?'修改時段':mode==='coach'?'安排課程':'選擇時段';
  const ticketRental = kind==='場租' && !(view.payment==='plan' && covered(view.member,view.date));
  const availableCourts = indexed(courts).filter(([id])=>id<3 || (mode!=='member'&&!ticketRental));
  if (!availableCourts.some(([id])=>id===view.court)) view.court=availableCourts[0][0];
  const [open, close]=mode==='member'?publicRentalHours(view.date):staffHours;
  const canRecordPast=mode==='desk'&&kind==='場租'&&!editId;
  const original=state.items.find(item=>item.id===editId);
  const lessonDurations=[1,2];
  if(lesson&&original?.kind===kind) {
    const previousDuration=original.end-original.start;
    if(!lessonDurations.includes(previousDuration)) lessonDurations.push(previousDuration);
  }
  if(lesson&&!lessonDurations.includes(view.duration)) view.duration=1;
  const multiBlock=mode==='desk'&&isBlock(kind)&&!editId;
  const wholeDay=multiBlock&&blockMode==='day';
  const dayStart=wholeDay?dayBlockStart(view.date):undefined;
  const dayConflict=dayStart!==undefined&&collision(view.date,view.court,dayStart,close);
  if(multiBlock) view.duration=1;
  const starts=[];
  for(let hour=open;hour+view.duration<=close;hour++) {
    if((canRecordPast||at(view.date,hour)>Date.now())&&!collision(view.date,view.court,hour,hour+view.duration,lesson?view.coach:undefined)) starts.push(hour);
  }
  if(original?.date===view.date && !Number.isInteger(original.start) &&
      original.end-original.start===view.duration && at(view.date,original.start)>Date.now() &&
      !collision(view.date,view.court,original.start,original.end,lesson?view.coach:undefined)) {
    starts.push(original.start);
    starts.sort((a,b)=>a-b);
  }
  if(!starts.includes(view.start)) view.start=starts[0];
  if(multiBlock) for(const hour of blockHours) if(!starts.includes(hour)) blockHours.delete(hour);
  const needsRegistryMember=canScheduleStudents&&!editId&&kind==='場租';
  const rentalMember=mode==='member'?demoMember:view.member;
  const rentalPlan=state.memberships[rentalMember];
  const canUsePlan=covered(rentalMember,view.date);
  const rentalMethods=[['ticket','計次券 · 剩餘 '+state.points[rentalMember]+' 點'],...plans.filter(([type])=>rentalPlan?.type===type).map(([type])=>{
    const label={month:'月繳',quarter:'季繳',year:'年繳'}[type];
    const status=canUsePlan?'剩餘 '+state.planPoints[rentalPlan.id]+' 點':'所選日期不在有效期內';
    return [canUsePlan?'plan':type,label+'會員 · '+status,!canUsePlan];
  })];
  const planPayment=canUsePlan&&view.payment==='plan';
  const topUps=view.court<2?topUpBalances(rentalMember,editId).filter(credit=>
    credit.from<=view.date&&view.date<=credit.until&&taipei(new Date())<=credit.until):[];
  for(const credit of topUps) rentalMethods.push([credit.payment,'儲值點數 · '+ticketsById.get(credit.product)[1]+
    ' · 剩餘 '+credit.balance.toLocaleString('zh-TW')+' 點 · '+credit.rate+' 點／小時']);
  const selectedTopUp=topUps.find(credit=>credit.payment===view.payment);
  const quotedCost=selectedTopUp?selectedTopUp.rate*view.duration:rentalCost(view.court,view.duration);
  const courseKinds=['一對一','一對二','團體課','彈性團班'];
  const operationKinds=mode==='desk'
    ?['場租',publicPauseKind,'封鎖',...(canScheduleStudents&&!editId?[]:courseKinds)]
    :courseKinds;
  get('form').innerHTML=
    (mode==='member'?'':select('操作','kind',operationKinds.map(x=>[x,bookingKindLabel(x)]),kind))+
    (lesson?select('教練','coach',indexed(coaches),view.coach):kind==='場租'&&mode==='desk'?rentalMemberPicker():'')+
    '<label>日期<input type="date" name="date" value="'+view.date+'"'+(canRecordPast?'':' min="'+taipei(new Date())+'"')+'></label>'+
    select('場地','court',availableCourts,view.court)+
    (multiBlock?select('封鎖方式','blockMode',[['day','整天'],['hours','指定時段']],blockMode):lesson?select('時長','duration',lessonDurations.map(hours=>[hours,hours+' 小時']),view.duration):
      select('時長','duration',Array.from({length:isBlock(kind)?24:8},(_,i)=>[i+1,(i+1)+' 小時']),view.duration))+
    (kind==='場租'&&!needsRegistryMember?select('預約球位方式','payment',rentalMethods,selectedTopUp?.payment??(planPayment?'plan':'ticket')):'')+
    (mode==='member'?'<div class="wide"><button type="button" data-member-page="tickets" data-show-memberships>查看月繳、季繳與年繳方案</button></div>':'')+
    (needsRegistryMember?'<p class="wide hint">請搜尋並選擇會員，再到會員資料頁選擇付款方式並確認預約。</p>':kind==='場租'?'<p class="wide hint">'+(selectedTopUp?'儲值每小時 '+selectedTopUp.rate+' 點。':'開放打位A、開放打位B 每小時 1 點，VIP 每小時 3 點。')+'此次預約扣 '+quotedCost.toLocaleString('zh-TW')+' 點。</p>':'')+
    (kind==='彈性團班'?'<label>開放名額<input type="number" name="capacity" min="1" max="4" step="1" value="'+
      (Math.min(view.capacity??3,4))+'" required></label>':lesson?studentPicker():'')+
    (kind==='一對二'?select('一對二課卡持有人','pairMode',[
      ['separate','兩位各持券'],['representative','一位代表持券']
    ],view.pairMode??'separate'):'')+
    (wholeDay?'<p class="wide hint">'+(dayStart===undefined?'當天沒有尚未開始的時段。':
      dayConflict?'這段時間已有預約或封鎖，請改用「指定時段」。':
      (kind===publicPauseKind?'暫停自助預約 ':'封鎖 ')+clock(dayStart)+'–'+clock(close))+'</p>':
    '<div class="wide"><p>'+(multiBlock?'封鎖時段（可複選，每格 1 小時） · 已選 '+blockHours.size+' 格':'開始時間')+'</p><div class="slots">'+
    (starts.length?starts.map(hour=>'<button type="button" data-'+(multiBlock?'block-hour':'start')+'="'+hour+'" aria-pressed="'+
      (multiBlock?blockHours.has(hour):view.start===hour)+'">'+clock(hour)+(multiBlock?'–'+clock(hour+1):'')+'</button>').join(''):'<p>沒有可預約的時段</p>')+'</div></div>')+
    (needsRegistryMember?'<button type="button" class="wide primary" data-find-member>搜尋會員</button>':
    '<button class="wide primary"'+((wholeDay?dayStart===undefined||dayConflict:multiBlock?!blockHours.size:view.start===undefined)?' disabled':'')+'>'+(editId?'儲存修改':lesson?'排課並保留場地':kind===publicPauseKind?'暫停自助預約':kind==='封鎖'?'封鎖時段':'確認預約 · 扣 '+quotedCost+' 點')+'</button>')+
    (editId?'<button type="button" class="wide" id="stop-edit">返回新增</button>':'');
  const rentalSearch=get('form').querySelector('[data-rental-member-search]');
  if(rentalSearch) searchRentalMembers(rentalSearch);
  if(needsRegistryMember) get('form').querySelector('[data-find-member]').onclick=()=>{
    rentalSearch.closest('details').open=true;
    rentalSearch.focus();
  };
  if(lesson&&kind!=='彈性團班') {
    get('form').querySelector('[data-student-search]').value=studentQuery;
    updateStudentPicker();
  }
  renderCalendar(mode);
  renderWallet(mode);
  renderSchedule(mode);
  renderMember();
}
function shiftDate(date,days) {
  return taipei(new Date(at(date,12)+days*86400000));
}
function calendarPeriod(date) {
  const anchor=new Date(at(date,12));
  if(calendarMode==='week') {
    const start=shiftDate(date,-((anchor.getUTCDay()+6)%7));
    return Array.from({length:7},(_,i)=>shiftDate(start,i));
  }
  const first=date.slice(0,7)+'-01';
  const weekday=new Date(at(first,12)).getUTCDay();
  const start=shiftDate(first,-((weekday+6)%7));
  return Array.from({length:42},(_,i)=>shiftDate(start,i));
}
function calendarEventTitle(item) {
  const names=item.registryStudents?.length?item.registryStudents.map(student=>student.name).join('、'):
    isGroup(item.kind)?'':isClass(item.kind)?(item.students||[]).map(id=>members[id]).filter(Boolean).join('、'):
    item.kind==='場租'?(item.registryName||members[item.member]):'';
  return names||bookingKindLabel(item.kind);
}
function calendarEventKind(item) {
  const kind=bookingKindLabel(item.kind);
  return calendarEventTitle(item)===kind?'':kind+' · ';
}
function calendarBookingButton(item, label, className='') {
  return '<button type="button" class="'+className+'" data-calendar-booking="'+item.id+'">'+label+'</button>';
}
const calendarBookingDialog=document.createElement('dialog');
calendarBookingDialog.className='panel';
calendarBookingDialog.style.maxWidth='min(92vw, 520px)';
calendarBookingDialog.setAttribute('aria-labelledby','calendar-booking-title');
document.body.append(calendarBookingDialog);
function coachStudentDetails(member) {
  return '<details class="ticket-rule"><summary>'+members[member]+'</summary>'+
    '<p>剩餘課程堂數 '+state.lessons[member]+' 堂</p>'+
    '<p>彈性團班餘額 '+flexiblePointBalance(member)+' 點</p>'+
    courseExpiryContent(member)+'</details>';
}
function showCalendarBooking(item,mode) {
  const withRoster=mode==='desk'||(isClass(item.kind)&&item.coach===view.coach);
  const people=item.kind==='場租'?[item.member]:item.students??[];
  const names=item.registryMember?'<p>'+escapeHtml(item.registryName)+(item.payment==='pos-cash'?' · POS 收現':'')+'</p>':withRoster&&people.length?'<ul>'+people.map(member=>'<li>'+
    (signedInDesk?members[member]:mode==='desk'?'<button type="button" data-calendar-member="'+member+'">'+members[member]+'</button>':
      coachStudentDetails(member))+
    '</li>').join('')+'</ul>':'';
  calendarBookingDialog.innerHTML='<h2 id="calendar-booking-title">'+bookingKindLabel(item.kind)+'</h2>'+
    '<p>'+item.date+' · '+clock(item.start)+'–'+clock(item.end)+' · '+courts[item.court]+'</p>'+
    (isClass(item.kind)?'<p>教練 '+(coaches[item.coach]||'未指定')+'</p>':'')+names+
    (canEditBooking(item,mode)?'<button type="button" data-edit="'+item.id+'">修改時間</button> ':'')+
    '<button type="button" data-close-calendar-booking>關閉</button>';
  calendarBookingDialog.showModal();
}
calendarBookingDialog.addEventListener('click',event=>{
  const button=event.target.closest('button');
  if(!button) return;
  const {calendarMember,closeCalendarBooking,edit}=button.dataset;
  if(closeCalendarBooking!==undefined||edit) calendarBookingDialog.close();
  if(calendarMember===undefined||role()!=='desk') return;
  calendarBookingDialog.close();
  get('member-lookup-search').value='';
  lookupMember=Number(calendarMember);
  staffPage='member-lookup';
  refresh();
  get('title').scrollIntoView({block:'start'});
});
function calendarOverview() {
  const dates=calendarPeriod(view.date);
  const today=taipei(new Date());
  const weekday=['一','二','三','四','五','六','日'];
  const dayButton=(date,label)=>'<button type="button" class="date-link'+(date===today?' current-date':'')+'" data-calendar-date="'+date+'">'+label+'</button>';
  const entries=Object.groupBy(state.items.filter(item=>!item.cancelledAt&&(role()==='desk'||item.kind!==publicPauseKind)),item=>item.date);
  if(calendarMode==='month') {
    return '<div class="calendar-scroll"><table class="month-table"><thead><tr>'+
      weekday.map(day=>'<th scope="col">週'+day+'</th>').join('')+
      '</tr></thead><tbody>'+Array.from({length:6},(_,week)=>'<tr>'+
        dates.slice(week*7,week*7+7).map(date=>{
          const items=entries[date]||[];
          return '<td class="'+(date.slice(0,7)===view.date.slice(0,7)?'':'other-month')+'">'+
            dayButton(date,Number(date.slice(-2)))+
            items.slice(0,2).map(item=>calendarBookingButton(item,'<strong>'+escapeHtml(calendarEventTitle(item))+
              '</strong><span>'+calendarEventKind(item)+clock(item.start)+' · '+courts[item.court]+'</span>','month-event')).join('')+
            (items.length>2?dayButton(date,'另有 '+(items.length-2)+' 筆'):'')+'</td>';
        }).join('')+'</tr>').join('')+'</tbody></table></div>';
  }
  const [open,close]=staffHours;
  const rows=Array.from({length:close-open},(_,i)=>{
    const hour=open+i;
    return '<tr><th scope="row">'+clock(hour)+'</th>'+dates.map(date=>{
      const items=(entries[date]||[]).filter(item=>Math.floor(item.start)===hour);
      return '<td>'+items.map(item=>
        calendarBookingButton(item,'<strong>'+escapeHtml(calendarEventTitle(item))+
        '</strong><span>'+calendarEventKind(item)+courts[item.court]+'</span><span>'+clock(item.start)+'–'+clock(item.end)+'</span>','week-event')).join('')+'</td>';
    }).join('')+'</tr>';
  });
  return '<div class="calendar-scroll" tabindex="0" aria-label="週行事曆"><table class="week-table"><thead><tr><th scope="col">時間</th>'+
    dates.map((date,i)=>'<th scope="col">'+dayButton(date,'週'+weekday[i]+' '+date.slice(5).replace('-','/'))+'</th>').join('')+
    '</tr></thead><tbody>'+rows.join('')+'</tbody></table><div id="now-line" class="now-line" hidden><span></span></div></div>';
}
function renderCalendar(mode) {
  const panel=get('calendar');
  panel.hidden=mode==='member'||staffPage!=='calendar';
  if(panel.hidden) {
    panel.replaceChildren();
    return;
  }
  const [open,close]=staffHours;
  const dayItems=state.items.filter(item=>!item.cancelledAt&&item.date===view.date&&
    (mode==='desk'||item.kind!==publicPauseKind));
  const rows=[];
  for(let hour=open;hour<close;hour++) {
    const cells=courts.map((court,id)=>{
      const occupied=dayItems.filter(entry=>entry.court===id&&entry.start<hour+1&&entry.end>hour);
      if(occupied.length) {
        return '<td>'+occupied.map(item=>{
          const type=isClass(item.kind)?'lesson':item.kind==='場租'?'rental':'blocked';
          const detail=isClass(item.kind)?coaches[item.coach]:'';
          const label='<strong>'+escapeHtml(calendarEventTitle(item))+'</strong><span>'+calendarEventKind(item)+clock(item.start)+'–'+clock(item.end)+'</span>'+
            (detail&&item.start>=hour?'<span>'+detail+'</span>':'');
          return '<div class="hour-event '+type+'">'+calendarBookingButton(item,label)+'</div>';
        }).join('')+'</td>';
      }
      const elapsed=at(view.date,hour)<=Date.now();
      return '<td>'+(elapsed?'':
        '<button type="button" class="free" data-calendar-court="'+id+'" data-calendar-hour="'+hour+'" aria-label="'+court+' '+clock(hour)+' 選擇空檔"></button>')+'</td>';
    }).join('');
    rows.push('<tr><th scope="row">'+clock(hour)+'</th>'+cells+'</tr>');
  }
  const dates=calendarMode==='week'?calendarPeriod(view.date):[];
  const dayTitle=calendarMode==='day'?calendarDate.format(at(view.date,12)):
    calendarMode==='week'?dates[0].replaceAll('-','/')+' – '+dates[6].replaceAll('-','/'):
    view.date.slice(0,4)+' 年 '+Number(view.date.slice(5,7))+' 月';
  const operatingHours=calendarMode==='day'?'後台排程 '+clock(open)+'–'+clock(close):'';
  const unit={day:'天',week:'週',month:'月'}[calendarMode];
  const tabs=[['day','日'],['week','週'],['month','月']].map(([id,label])=>
    '<button type="button" data-calendar-mode="'+id+'" aria-pressed="'+(calendarMode===id)+'">'+label+'</button>').join('');
  panel.innerHTML='<div class="calendar-header"><div><h2>'+dayTitle+'</h2><p class="calendar-hours">'+operatingHours+'</p></div>'+
    '<div class="calendar-nav">'+(mode==='coach'?select('教練','calendar-coach',indexed(coaches),view.coach):'')+
    '<div class="calendar-tabs" aria-label="行事曆檢視">'+tabs+'</div><button type="button" data-calendar-day="-1" aria-label="前一'+unit+'">‹</button>'+
    '<input aria-label="行事曆日期" type="date" id="calendar-date" value="'+view.date+'">'+
    '<button type="button" data-calendar-day="1" aria-label="後一'+unit+'">›</button>'+
    '<button type="button" data-calendar-day="0">今天</button></div></div>'+
    '<div class="calendar-meta"><span>'+courts.length+' 個場地</span><span id="calendar-clock"></span></div>'+
    (calendarMode!=='day'?calendarOverview():rows.length?'<div class="calendar-scroll" tabindex="0" aria-label="場地時段表"><table><thead><tr><th scope="col">時間</th>'+
      courts.map(court=>'<th scope="col">'+court+'</th>').join('')+'</tr></thead><tbody>'+rows.join('')+'</tbody></table><div id="now-line" class="now-line" hidden><span></span></div></div>':
      '<p>這一天沒有營業時段。</p>');
  positionNowLine();
}
function positionNowLine() {
  const timeDisplay=get('calendar-clock');
  if(!timeDisplay) return;
  const line=get('now-line');
  const now=Date.now();
  const today=taipei(new Date(now));
  const [open]=staffHours;
  const weekDates=calendarMode==='week'?calendarPeriod(view.date):[];
  const todayColumn=weekDates.indexOf(today);
  const isToday=calendarMode==='week'?todayColumn>=0:view.date===today;
  const time=taipeiTime.format(now);
  timeDisplay.textContent='台灣時間 '+time;
  timeDisplay.classList.toggle('live-clock',isToday);
  if(!line) return;
  line.hidden=!(isToday);
  if(line.hidden) return;
  const body=line.previousElementSibling.tBodies[0];
  const from=at(today,open);
  const offset=(now-from)/3600000;
  const row=body.rows[Math.floor(offset)];
  if(!row) return;
  const bounds=line.parentElement.getBoundingClientRect();
  const column=calendarMode==='week'?row.cells[todayColumn+1]:row.cells[0];
  line.style.top=(row.getBoundingClientRect().top-bounds.top+line.parentElement.scrollTop+row.offsetHeight*(offset%1))+'px';
  line.style.left=(calendarMode==='week'?column.getBoundingClientRect().left-bounds.left+line.parentElement.scrollLeft:column.offsetWidth)+'px';
  line.style.width=(calendarMode==='week'?column.offsetWidth:body.offsetWidth-column.offsetWidth)+'px';
  line.firstElementChild.textContent=time;
}
setInterval(positionNowLine,15000);
window.addEventListener('resize',positionNowLine);
get('calendar').addEventListener('change',event=>{
  if(event.target.name==='calendar-coach'&&role()==='coach') view.coach=Number(event.target.value);
  else if(event.target.id==='calendar-date'&&event.target.value) view.date=event.target.value;
  else return;
  blockHours.clear();
  editId=undefined;
  refresh();
});
get('calendar').addEventListener('click',event=>{
  const button=event.target.closest('button');
  if(!button) return;
  if(button.dataset.calendarBooking) {
    const item=state.items.find(entry=>entry.id===button.dataset.calendarBooking);
    if(item&&!item.cancelledAt&&role()!=='member') showCalendarBooking(item,role());
    return;
  }
  const {calendarDay,calendarCourt,calendarHour,calendarMode:nextMode,calendarDate:chosenDay}=button.dataset;
  blockHours.clear();
  if(nextMode||chosenDay) {
    calendarMode=nextMode||'day';
    if(chosenDay) view.date=chosenDay;
    refresh();
  } else if(calendarDay!==undefined) {
    const day=Number(calendarDay);
    if(!day) view.date=taipei(new Date());
    else if(calendarMode==='month') {
      const month=new Date(at(view.date.slice(0,7)+'-01',12));
      month.setUTCMonth(month.getUTCMonth()+day);
      view.date=taipei(month);
    } else view.date=shiftDate(view.date,day*(calendarMode==='week'?7:1));
    editId=undefined;
    announce('');
    refresh();
  } else if(calendarCourt!==undefined) {
    editId=undefined;
    view.court=Number(calendarCourt);
    view.start=Number(calendarHour);
    view.duration=1;
    staffPage='booking';
    refresh();
    get('form-title').scrollIntoView({block:'start'});
    if(view.start!==Number(calendarHour)) warn('所選時間沒有連續 1 小時可用，請查看其他時段。');
    else announce('');
  }
});
function membershipLabel(member) {
  const plan=state.memberships[member];
  if(!plan) return '尚未開通球位會員方案';
  const today=taipei(new Date());
  const days=(at(plan.until,0)-at(today,0))/86400000;
  const status=days<0?'已到期':days===0?'今日到期':'距到期還有 '+days+' 天';
  return planName(plan)+'會員 · 有效至 '+plan.until+' · '+status+' · 剩餘 '+state.planPoints[plan.id]+' 點';
}
const membershipDrafts = new Map();
const membershipMessages = new Map();
function suggestedMembershipExpiry(type,today) {
  return type==='month'?shiftDate(today,29):calendarMonthsAfter(today,type==='quarter'?3:12);
}
function membershipDurationText(type,today,until) {
  const days=(at(until,0)-at(today,0))/86400000+1;
  if(!Number.isFinite(days)||days<1) return '';
  const term={month:'30 天',quarter:'3 個月',year:'1 年'}[type];
  return '方案效期 '+term+' · 從今天到所選到期日共 '+days+' 天（含首尾）';
}
function membershipForm(member) {
  const current=state.memberships[member];
  const draft=membershipDrafts.get(member);
  const type=draft?.type||current?.type||'month';
  const today=taipei(new Date());
  const until=draft?.until??current?.until??suggestedMembershipExpiry(type,today);
  const purchasedOn=draft?.purchasedOn??current?.purchasedOn??'';
  return '<form class="membership" data-member="'+member+'" novalidate>'+
    select('會員方案','type',plans,type)+
    '<label>購買日期（選填）<input type="date" name="purchasedOn" max="'+today+'" value="'+purchasedOn+'"></label>'+
    '<label>有效至<input type="date" name="until" min="'+today+'" value="'+until+'" required></label>'+
    '<p class="wide hint membership-duration">'+membershipDurationText(type,today,until)+'</p>'+
    '<button type="button" data-calculate-expiry>按方案重算日期</button>'+
    '<button type="submit" class="primary">儲存會員方案</button>'+
    '<p class="wide membership-feedback" role="status" id="membership-feedback-'+member+'"></p></form>';
}
function showMembershipMessage(member,message) {
  membershipMessages.set(member,message);
  const output=get('membership-feedback-'+member);
  if(output) output.textContent=message;
}
function updateMembershipDraft(form,calculate) {
  const today=taipei(new Date());
  const type=form.elements.type.value;
  const expiry=form.elements.until;
  if(calculate) expiry.value=suggestedMembershipExpiry(type,today);
  const member=Number(form.dataset.member);
  membershipDrafts.set(member,{type,until:expiry.value,purchasedOn:form.elements.purchasedOn.value});
  form.querySelector('.membership-duration').textContent=membershipDurationText(type,today,expiry.value);
  showMembershipMessage(member,'');
}
get('wallet').addEventListener('input',event=>{
  const form=event.target.closest('.membership');
  if(form) updateMembershipDraft(form,event.target.name==='type');
});
get('wallet').addEventListener('click',event=>{
  const button=event.target.closest('[data-calculate-expiry]');
  if(button) updateMembershipDraft(button.form,true);
});
function topUpAccountContent(member,staff=false) {
  const orders=state.checkoutOrders.filter(order=>order.member===member).slice().reverse();
  const credits=topUpBalances(member);
  const pending=staff?orders.filter(order=>order.confirmedAt&&order.pendingItems?.some(id=>id.startsWith('top-up-'))):[];
  return '<details class="panel"><summary>儲值專案'+(pending.length?'（'+pending.length+' 筆待開通）':'')+'</summary>'+
    (credits.length?credits.map(credit=>'<div class="row"><strong>'+ticketsById.get(credit.product)[1]+
      '</strong><p>儲值 '+credit.points.toLocaleString('zh-TW')+' 點 · 贈送 '+credit.bonus.toLocaleString('zh-TW')+
      ' 點 · 剩餘 '+credit.balance.toLocaleString('zh-TW')+' 點</p><p>效期 '+credit.from+' 至 '+credit.until+'</p></div>').join(''):'<p>目前沒有已開通的儲值專案。</p>')+
    pending.map(order=>'<div class="row"><p>'+order.pendingItems.filter(id=>id.startsWith('top-up-')).map(ticketName).join('、')+
      ' · 已收款</p><button type="button" data-issue-top-up="'+order.id+'">開通儲值專案</button></div>').join('')+'</details>';
}
get('wallet').addEventListener('click',async event=>{
  const button=event.target.closest('[data-issue-top-up]');
  if(!button||role()!=='desk'||pending) return;
  const member=Number(button.closest('[data-wallet-member]').dataset.walletMember);
  if(await sharedAction('/api/orders/issue-top-up',{id:button.dataset.issueTopUp})) {
    get('wallet').querySelector('[data-wallet-member="'+member+'"] details').open=true;
    announce('儲值專案已開通。');
  }
});
function renderWallet(mode) {
  if(signedInDesk) return;
  get('wallet').innerHTML=mode==='member'?'<h2>'+members[demoMember]+'的會員帳戶</h2><div class="points">'+state.points[demoMember]+' 點計次券</div><p>'+membershipLabel(demoMember)+'</p><p>剩餘課程堂數 '+state.lessons[demoMember]+' 堂</p>':
    mode==='desk'?'<h2 class="member-list-title">會員名單</h2>'+members.map((name,i)=>'<div class="row" data-wallet-member="'+i+'"><strong>'+name+'</strong><p>'+state.points[i]+' 點計次券 · '+state.lessons[i]+' 堂</p><p>'+membershipLabel(i)+'</p><button type="button" data-add="'+i+'">加 1 點計次券</button>'+
      membershipForm(i)+topUpAccountContent(i,true)+'</div>').join(''):
    '<h2>教練可上課時間</h2><form id="availability"><label>日期<input name="date" type="date" value="'+view.date+'" required></label><label>開始<input name="from" type="time" step="3600" required></label><label>結束<input name="to" type="time" step="3600" required></label><button class="primary">儲存可上課時間</button></form>'+Object.entries(state.availability).filter(([key])=>key.startsWith(view.coach+'/')).map(([key,value])=>'<p>'+key.split('/')[1]+'　'+value.join('–')+'</p>').join('');
  if(mode==='desk') {
    for(const [member,message] of membershipMessages) showMembershipMessage(member,message);
  }
}
function deskFlexBookingForm(item) {
  if(item.students.length>=Math.min(item.capacity,4)) return '<p>已額滿</p>';
  const available=indexed(selectableMembers).filter(([id])=>!item.students.includes(id));
  if(!available.length) return '';
  return '<form class="desk-flex-booking" data-class-id="'+item.id+'">'+
    select('代訂會員','member',[['','請選擇會員',true],...available],'')+
    '<button type="submit">代訂彈性團班</button></form>';
}
function groupCancellationControls(item) {
  const leave=item.students?.length?'<form class="group-leave" data-class-id="'+item.id+'">'+
    select('請假學員','member',[['','請選擇學員',true],...item.students.map(id=>[id,members[id]])],'')+
    (item.kind==='團體課'?select('堂數處理','chargeLesson',[
      ['','請選擇是否扣堂',true],['yes','扣 1 堂'],['no','不扣堂']
    ],''):'')+'<button type="submit">登記當天請假</button></form>':'';
  const cancel=item.kind==='彈性團班'?'<button type="button" data-cancel-group="'+item.id+'">未成班 · 取消整堂</button>':'';
  return leave+cancel;
}
get('schedule').addEventListener('submit',async event=>{
  const form=event.target;
  const leave=form.matches('.group-leave');
  if(!leave&&!form.matches('.desk-flex-booking')) return;
  event.preventDefault();
  const mode=role();
  if(pending||revision<0||(mode!=='desk'&&!(leave&&mode==='coach'))) return;
  const member=form.elements.member.value;
  if(!member) return warn('請先選擇學員。');
  const decision=form.elements.chargeLesson?.value;
  if(decision==='') return warn('請選擇是否扣 1 堂。');
  const chargeLesson=decision===undefined?undefined:decision==='yes';
  const details=decision===undefined?'彈性團班將依 24 小時規則處理點數。':chargeLesson?'會扣 1 堂。':'本次不扣堂。';
  if(leave&&!window.confirm('確認為 '+members[member]+' 登記當天請假？'+details)) return;
  const ok=await sharedAction(leave?'/api/classes/leave':'/api/flex/book',{
    id:form.dataset.classId,member:Number(member),chargeLesson
  });
  if(ok) announce(leave?'已為 '+members[member]+' 登記當天請假。':'已為 '+members[member]+' 代訂彈性團班。');
});
get('schedule').addEventListener('click',async event=>{
  const button=event.target.closest('[data-cancel-group]');
  if(!button||pending||revision<0||!['desk','coach'].includes(role())) return;
  if(!window.confirm('確認取消整堂彈性團班？場地將釋出，已報名學員的預約額度會全數退回。')) return;
  if(await sharedAction('/api/classes/cancel',{id:button.dataset.cancelGroup})) {
    announce('已取消未成班課程、退回已報名學員的點數，並釋出場地。');
  }
});
let deskScheduleDate;
get('schedule').addEventListener('change',event=>{
  if(!event.target.matches('[data-schedule-date]')||!event.target.value) return;
  deskScheduleDate=event.target.value;
  renderSchedule('desk');
  get('schedule').querySelector('[data-schedule-date]').focus();
});
get('schedule').addEventListener('click',event=>{
  if(!event.target.closest('[data-schedule-today]')) return;
  deskScheduleDate=taipei(new Date());
  renderSchedule('desk');
  get('schedule').querySelector('[data-schedule-today]').focus();
});
function renderSchedule(mode) {
  get('schedule-title').textContent=mode==='member'?'我的預約':mode==='coach'?'我的課程':'場地行程';
  const visible=state.items.filter(item=>mode==='desk'||(mode==='member'&&item.kind==='場租'&&item.member===demoMember)||(mode==='coach'&&item.coach===view.coach));
  const openEntries=new Set([...get('schedule').querySelectorAll('details[data-schedule-entry][open]')]
    .map(entry=>entry.dataset.scheduleEntry));
  const cancelledOpen=get('schedule').querySelector('.schedule-cancelled')?.open;
  const renderRow=item=>{
    const future=!item.cancelledAt&&at(item.date,item.start)>Date.now();
    const cancel=mode==='member'&&future;
    const refund=rentalRefund(item);
    const finish=!item.cancelledAt&&item.kind!=='彈性團班'&&isClass(item.kind)&&at(item.date,item.end)<=Date.now()&&!item.charged&&mode==='coach';
    const time=clock(item.start)+'–'+clock(item.end);
    const title=bookingKindLabel(item.kind)+(item.cancelledAt?' · '+(item.cancellationReason||'已取消'):'');
    const heading=mode==='desk'?'<details class="schedule-entry" data-schedule-entry="'+item.id+'"'+(openEntries.has(item.id)?' open':'')+'><summary><time>'+time+'</time> <strong>'+title+
      (item.kind==='場租'?' · '+escapeHtml(item.registryName||members[item.member]||''):isClass(item.kind)&&item.coach!==undefined?' · '+memberCoachLabel(item):'')+
      (item.payment==='pos-cash'?' · POS 收現':'')+(item.cancelledAt?' · '+courts[item.court]:'')+
      '</strong></summary><div class="schedule-entry-body">':
      '<div class="row"><strong>'+title+' · '+courts[item.court]+'</strong><p>'+item.date+'　'+time+'</p>';
    return heading+
      (item.cancelledAt?'<p>取消時間 '+item.cancelledAt.replace('T',' ').slice(0,16)+
        (item.payment==='pos-cash'?' · 未扣券':item.kind==='場租'?' · 退回 '+item.refundedPoints+' 點':item.cancellationReason==='未成班'?' · 已退回報名點數':'')+'</p>':'')+
      (item.groupAbsences?.length?'<p>請假：'+item.groupAbsences.map(entry=>members[entry.member]+
        (entry.chargedLessons?'（已扣 1 堂）':'（未扣堂）')).join('、')+'</p>':'')+
      (!item.cancelledAt&&item.kind==='彈性團班'&&item.flexEnrollments?.some(entry=>entry.cancelledAt)?
        '<p>取消紀錄：'+item.flexEnrollments.filter(entry=>entry.cancelledAt).map(entry=>members[entry.member]+
        (entry.returnedPoints?'（已退點）':'（未退點）')).join('、')+'</p>':'')+
      (item.kind==='彈性團班'?'<p>已預約 '+item.students.length+' / '+Math.min(item.capacity,4)+' 位</p>':'')+
      (item.students?.length?(mode==='coach'&&!item.cancelledAt?
        item.students.map(coachStudentDetails).join(''):'<p>'+item.students.map(id=>members[id]).join('、')+'</p>'):'')+
      (item.pairRepresentative?'<p>兩人上課 · 由代表帳戶扣 1 堂</p>':'')+
      (item.charged?'<p>已扣堂：'+item.charged.map(id=>members[id]).join('、')+'</p>':'')+
      (item.kind==='場租'?'<p>'+ (item.payment==='pos-cash'?'POS 收現（未扣券）':item.payment==='plan'?'會員方案':isTopUpPayment(item.payment)?'儲值點數':'計次券')+'</p>':'')+
      (cancel?'<button data-cancel="'+item.id+'">'+(refund?'取消並退 '+refund+' 點':originalCost(item)?'取消預約（不退點）':'取消預約')+'</button>':'')+
      (future&&mode==='desk'&&item.kind==='彈性團班'?deskFlexBookingForm(item):'')+
      (future&&mode!=='member'&&isGroup(item.kind)?groupCancellationControls(item):'')+
      (canEditBooking(item,mode)?'<button data-edit="'+item.id+'">'+(isBlock(item.kind)?'修改':'修改時間')+'</button>':'')+
      (at(item.date,item.end)>Date.now()&&mode==='desk'&&isBlock(item.kind)?'<button data-unblock="'+item.id+'">'+(item.kind===publicPauseKind?'恢復自助預約':'解除封鎖')+'</button>':'')+
      (finish?'<div>'+item.students.map(id=>'<label><input style="width:auto" type="checkbox" data-attendance="'+item.id+'" value="'+id+'" checked>'+members[id]+' </label>').join('')+'</div><button data-charge="'+item.id+'">確認出席並扣堂</button>':'')+(mode==='desk'?'</div></details>':'</div>');
  };
  const schedule=get('schedule');
  if(mode!=='desk') {
    schedule.innerHTML=visible.map(renderRow).join('')||'<p>目前沒有預約</p>';
    return;
  }

  const date=deskScheduleDate||view.date;
  const dayItems=visible.filter(item=>item.date===date).sort((a,b)=>a.start-b.start);
  const bookings=dayItems.filter(item=>!item.cancelledAt);
  const cancelled=dayItems.filter(item=>item.cancelledAt);
  schedule.innerHTML='<div class="schedule-date"><label>查看日期<input type="date" data-schedule-date value="'+date+'"></label>'+
    '<button type="button" data-schedule-today>今天</button></div>'+
    (bookings.length?courts.map((court,id)=>{
      const rows=bookings.filter(item=>item.court===id);
      return rows.length?'<section class="schedule-court"><h3>'+court+'</h3>'+rows.map(renderRow).join('')+'</section>':'';
    }).join(''):'<p>這天沒有場地行程。</p>')+
    (cancelled.length?'<details class="schedule-cancelled"'+(cancelledOpen?' open':'')+'><summary>已取消（'+cancelled.length+' 筆）</summary>'+
      cancelled.map(renderRow).join('')+'</details>':'');
}
function announce(message, isError=false) {
  const status=get('status');
  status.classList.toggle('is-error',isError);
  status.setAttribute('role',isError?'alert':'status');
  status.textContent=message;
}
function warn(message) { announce(message,true); }
function changed(event) {
  const field=event.target;
  if (!field.name||field.name==='capacity') return;
  if(field.name==='blockMode') {
    blockMode=field.value;
    refresh();
    return;
  }
  if(['date','court','kind'].includes(field.name)) blockHours.clear();
  if(field.name==='students') {
    view.students=Array.from(get('form').querySelectorAll('[name="students"]:checked'),input=>Number(input.value));
    announce('');
    updateStudentPicker();
    return;
  }
  if(field.name==='kind') view.pairMode='separate';
  view[field.name]=['date','kind','payment','pairMode'].includes(field.name)?field.value:Number(field.value);
  announce('');
  refresh();
}
let lookupMember;
const deskRentalDrafts=new Map();
function deskRentalForm(member) {
  const draft=deskRentalDrafts.get(member);
  const products=[...ticketsById].filter(([id])=>ticketAccount(id)==='rental');
  const product=draft?.product??products[0][0];
  return '<details class="panel"'+(draft?' open':'')+'><summary>現場發放球位方案</summary>'+
    '<form data-desk-rental-member="'+member+'">'+select('球位方案','product',
      products.map(([id,ticket])=>[id,ticketName(id)+' · '+money(ticket[5])]),product)+
    '<label>iCHEF 單號<input name="reference" required maxlength="80" value="'+escapeHtml(draft?.reference??'')+'"></label>'+
    '<label>實收金額<input type="number" name="amount" required min="0" step="1" max="'+ticketsById.get(product)[5]+
    '" value="'+escapeHtml(draft?.amount??ticketsById.get(product)[5])+'"></label>'+
    '<button type="submit" class="primary">確認已收款並發放</button></form></details>';
}
get('member-lookup-detail').addEventListener('input',event=>{
  const form=event.target.closest('[data-desk-rental-member]');
  if(!form) return;
  const member=Number(form.dataset.deskRentalMember);
  if(event.target.name==='product') {
    const price=ticketsById.get(form.elements.product.value)[5];
    form.elements.amount.max=String(price);
    form.elements.amount.value=String(price);
  }
  deskRentalDrafts.set(member,{...Object.fromEntries(new FormData(form))});
});
async function submitTicketExpiry(form) {
  const phone=form.dataset.ticketExpiryPhone;
  const index=Number(form.dataset.ticketExpiryIndex);
  const lookup=registrySearch;
  const record=lookup.records.find(member=>member.phone===phone);
  const ticket=record?.tickets[index];
  if(!ticket) return;
  const button=form.querySelector('button');
  const status=form.querySelector('[role="status"]');
  if(button.disabled) return;
  button.disabled=true;
  try {
    const response=await fetch('/desk/ticket-expiry',{
      method:'POST',headers:{'Content-Type':'application/json'},
      body:JSON.stringify({phone,index,ticket,expiry:form.elements.expiry.value,reason:form.elements.reason.value})
    });
    if(response.status===401) return location.replace('/desk/lookup');
    const result=await response.json();
    if(response.status===409) {
      if(registrySearch===lookup&&staffPage==='member-lookup') {
        registrySearch.query='';
        renderMemberLookup();
        announce(result.error);
      }
      return;
    }
    if(!response.ok) {
      status.textContent=result.error;
      return;
    }
    record.tickets[index]=result.ticket;
    if(staffPage==='member-lookup'&&registrySearch===lookup) renderMemberLookup();
    announce('已展延至 '+result.ticket.expiry+'。');
  } catch {
    status.textContent='暫時無法確認是否已儲存，請重新查詢票券。';
  } finally {
    button.disabled=false;
  }
}
get('member-lookup-detail').addEventListener('submit',async event=>{
  const form=event.target;
  if(!form.matches('[data-desk-rental-member]')) return;
  event.preventDefault();
  if(role()!=='desk'||pending||revision<0) return;
  const member=Number(form.dataset.deskRentalMember);
  const {product,reference,amount}=Object.fromEntries(new FormData(form));
  const draft=deskRentalDrafts.get(member);
  const id=draft?.id??crypto.randomUUID();
  deskRentalDrafts.set(member,{id,product,reference,amount});
  if(await sharedAction('/api/orders/issue-rental-at-desk',{id,member,product,reference,amount:Number(amount)})) {
    deskRentalDrafts.delete(member);
    renderMemberLookup();
    announce('已登記 iCHEF 入帳並發放 '+ticketName(product)+'。');
  }
});
let registrySearch={query:'',token:null,records:[],message:''};
let selectedRegistryPhone;
function registryRenewalForm(selected) {
  const box=document.createElement('details');
  const summary=document.createElement('summary');
  summary.textContent='續購課程或會員方案';
  const form=document.createElement('form');
  form.className='ticket-facts';
  form.innerHTML='<label>商品<select name="product"></select></label>'+
    '<label>數量<input name="quantity" type="number" min="1" max="30" value="1" required></label>'+
    '<label>實收金額<input name="amount" type="number" min="0" required></label>'+
    '<label>付款方式<select name="method"><option value="cash">現金</option><option value="transfer">匯款</option></select></label>'+
    '<label hidden>匯款後五碼<input name="last" pattern="[0-9]{5}" maxlength="5"></label>'+
    '<button type="submit">確認已收款並發券</button>';
  const fields=form.elements;
  for(const [, , products] of ticketGroups) for(const [id] of products)
    fields.product.add(new Option(ticketName(id),id));
  const update=()=>{fields.amount.max=fields.amount.value=Number(fields.quantity.value)*ticketsById.get(fields.product.value)[5];};
  update();
  fields.product.onchange=fields.quantity.oninput=update;
  fields.method.onchange=()=>{fields.last.required=fields.method.value==='transfer';fields.last.parentElement.hidden=!fields.last.required;};
  form.onsubmit=async event=>{
    event.preventDefault();
    if(pending) return;
    const product=fields.product.value,quantity=Number(fields.quantity.value),amount=Number(fields.amount.value);
    if(!confirm('確認 '+selected.name+' 續購 '+ticketName(product)+' × '+quantity+'，實收 '+money(amount)+'？')) return;
    const key='renew:'+JSON.stringify([selected.phone,product,quantity,amount,fields.method.value,fields.last.value]);
    const id=sessionStorage.getItem(key)||crypto.randomUUID();
    sessionStorage.setItem(key,id);
    const ok=await sharedAction('/api/orders/renew',{id,phone:selected.phone,product,quantity,amount,method:fields.method.value,transferLastFive:fields.last.value});
    if(ok){sessionStorage.removeItem(key);announce('已收款並發券，可查看會員票券與結帳紀錄。');}
  };
  box.append(summary);
  for(const order of state.checkoutOrders.filter(o=>o.registryMember==='legacy:'+selected.phone&&!o.confirmedAt)){
    const button=document.createElement('button');
    button.type='button';button.textContent='核對待付款訂單：'+order.ids.map(ticketName).join('、')+' · '+money(order.total);
    button.onclick=()=>{staffPage='orders';orderPaymentFilter='pending';orderSearchQuery=order.id;orderPage=1;refresh();if(get('orders-search'))get('orders-search').value=order.id;};
    box.append(button);
  }
  box.append(form);
  return box;
}

function renderRegistryMatches(query,list,detail) {
  if(get('staff-member-lookup').dataset.deskSession!=='active') return false;
  const token='desk';
  if(registrySearch.query!==query||registrySearch.token!==token) {
    const lookup={query,token,records:[],message:''};
    registrySearch=lookup;
    if(query.length>=2) {
      lookup.message='查詢中…';
      setTimeout(async ()=>{
        if(registrySearch!==lookup||role()!=='desk'||staffPage!=='member-lookup') return;
        try {
          const response=await fetch('/desk/members',{
            method:'POST',headers:{'Content-Type':'application/json'},
            body:JSON.stringify({query})
          });
          if(response.status===401) {
            location.replace('/desk/lookup');
            return;
          }
          if(!response.ok) throw new Error();
          {
            lookup.records=await response.json();
            lookup.message=lookup.records.length===25?'顯示前 25 筆，請縮小查詢範圍。':'';
          }
        } catch {
          lookup.message='會員查詢暫時無法完成。';
        }
        if(registrySearch===lookup&&role()==='desk'&&staffPage==='member-lookup') renderMemberLookup();
      },250);
    }
  }
  for(const record of registrySearch.records) {
    const button=document.createElement('button');
    button.type='button';
    button.dataset.registryPhone=record.phone;
    button.setAttribute('aria-controls','member-lookup-detail');
    button.setAttribute('aria-pressed',String(record.phone===selectedRegistryPhone));
    button.textContent=[record.name,record.nickname,record.phone].filter(Boolean).join(' · ');
    list.append(button);
  }
  if(registrySearch.message) {
    const message=document.createElement('p');
    message.role='status';
    message.textContent=registrySearch.message;
    list.append(message);
  }
  const selected=registrySearch.records.find(record=>record.phone===selectedRegistryPhone);
  if(!selected) return false;
  detail.hidden=false;
  detail.replaceChildren();
  const panel=document.createElement('section');
  panel.className='panel';
  detail.append(panel);
  function add(tag,text) {
    const item=document.createElement(tag);
    item.textContent=text;
    panel.append(item);
  }
  panel.classList.add('registry-member-card');
  add('h2',selected.name);
  panel.append(registryRenewalForm(selected));
  const facts=document.createElement('dl');
  facts.className='ticket-facts';
  panel.append(facts);
  for(const [label,value] of [
    ['手機',selected.phone],['暱稱',selected.nickname],['會員方案',selected.plan]
  ]) {
    if(!value) continue;
    const fact=document.createElement('div');
    const term=document.createElement('dt');
    const definition=document.createElement('dd');
    term.textContent=label;
    definition.textContent=value;
    fact.append(term,definition);
    facts.append(fact);
  }
  const balances=document.createElement('section');
  balances.className='registry-balances';
  panel.append(balances);
  const title=document.createElement('h3');
  title.textContent='票券與儲值';
  balances.append(title);
  if(selected.points!==''&&selected.points!=null) {
    const points=document.createElement('p');
    points.textContent='儲值點數 '+selected.points+' 點（效期待確認）';
    balances.append(points);
  }
  for(const [index,ticket] of selected.tickets.entries()) {
    const card=document.createElement('div');
    card.className='row';
    const name=document.createElement('strong');
    const balance=document.createElement('p');
    name.textContent=ticket.ticket;
    balance.textContent='剩餘 '+(ticket.remaining===0?'0':ticket.remaining||'未填')+'／'+(ticket.total===0?'0':ticket.total||'未填')+
      ' · 到期日 '+(ticket.expiry||'未填');
    const details=document.createElement('details');
    const summary=document.createElement('summary');
    summary.textContent='展延到期日';
    const form=document.createElement('form');
    form.dataset.ticketExpiryIndex=index;
    form.dataset.ticketExpiryPhone=selected.phone;
    form.innerHTML='<label>新到期日<input type="date" name="expiry" required></label>'+
      '<label>展延備註（選填）<input name="reason" maxlength="120"></label>'+
      '<button type="submit">儲存展延</button><p class="wide" role="status"></p>';
    form.elements.expiry.min=taipei(new Date());
    details.append(summary,form);
    card.append(name,balance,details);
    balances.append(card);
  }
  if(!selected.tickets.length&&(selected.points===''||selected.points==null)) {
    const empty=document.createElement('p');
    empty.textContent='目前沒有票券或儲值點數。';
    balances.append(empty);
  }
  const chargeableLessons=state.items.filter(item=>!item.cancelledAt&&at(item.date,item.end)<=Date.now()
    &&item.registryStudents?.some(student=>student.sourceId==='legacy:'+selected.phone));
  if(chargeableLessons.length) {
    const charges=document.createElement('details');
    const summary=document.createElement('summary');
    summary.textContent='課後扣堂';
    charges.append(summary);
    for(const item of chargeableLessons.slice().reverse()) {
      const row=document.createElement('div');
      const lesson=document.createElement('p');
      lesson.textContent=item.date+' '+clock(item.start)+' · '+item.kind;
      row.append(lesson);
      if(item.registryCharges?.['legacy:'+selected.phone]) {
        lesson.append(' · 已扣 1 堂');
      } else {
        const form=document.createElement('form');
        form.dataset.lessonCharge=item.id;
        form.dataset.lessonPhone=selected.phone;
        form.innerHTML='<label>課券<select name="ticket" required><option value="">選課券類型，同類先扣近效期</option></select></label>'+
          '<button type="submit">扣 1 堂</button><p role="status"></p>';
        selected.tickets.forEach((ticket,index)=>{
          const label=String(ticket.ticket||'');
          const match=item.kind==='團體課'?/團體課|團班/.test(label):label.includes(item.kind);
          if(match&&!label.includes('彈性團班')&&Number(ticket.remaining)>0) {
            form.elements.ticket.add(new Option(label+'（第 '+(index+1)+' 張）',String(index)));
          }
        });
        if(form.elements.ticket.options.length>1) row.append(form);
        else lesson.append(' · 無可扣堂的課券');
      }
      charges.append(row);
    }
    panel.append(charges);
  }
  const binding=document.createElement('details');
  const bindingTitle=document.createElement('summary');
  bindingTitle.textContent='綁定 LINE';
  const bindingForm=document.createElement('form');
  bindingForm.dataset.lineBindingPhone=selected.phone;
  bindingForm.innerHTML='<label>一次性綁定碼<input name="code" inputmode="numeric" pattern="[0-9]{6}|[A-Za-z0-9_\\-]{12}" maxlength="12" placeholder="6 位數字" required autocomplete="off"></label>'+
    '<button type="submit">確認綁定</button><p class="wide" role="status"></p>';
  binding.append(bindingTitle,bindingForm);
  panel.append(binding);
  const draft=registryRentalDraft?.phone===selected.phone?registryRentalDraft:null;
  if(draft) {
    const back=document.createElement('button');
    back.type='button';
    back.textContent='返回預約管理';
    back.addEventListener('click',()=>{
      registryRentalDraft=undefined;
      staffPage='booking';
      refresh();
    });
    panel.append(back);
  }
  const owner='legacy:'+selected.phone;
  const eligible=selected.tickets.map((ticket,index)=>[index,ticket]).filter(([,ticket])=>
    (/^(20|40|60|100)\s*小時\s*\/\s*一年(?:半)?$/.test(ticket.ticket.trim())||
     ticket.ticket.trim()==='會員盃獨家優惠'||membershipTicketIds.has(ticket.product))&&Number(ticket.remaining)>0);
  if(draft) {
    add('h3','代訂球位');
    const form=document.createElement('form');
    form.dataset.registryBooking=selected.phone;
    form.innerHTML=
      '<label class="wide">付款方式<select name="ticket" required></select></label>'+
      select('球道','court',indexed(courts).slice(0,2),draft?.court)+
      '<label>日期<input type="date" name="date" value="'+(draft?.date||taipei(new Date()))+'" required></label>'+
      select('開始時間','start',Array.from({length:10},(_,i)=>[i+11,clock(i+11)]),draft?.start??13)+
      '<label>時數<input type="number" name="hours" min="1" max="8" step="1" value="'+(draft?.hours??1)+'" required></label>'+
      '<button class="primary" type="submit">確認代訂</button><p class="wide hint" data-pos-info hidden>請在 POS 核對優惠資格及價格並收現。此處只記錄預約，不扣券，也不會自動收款。</p>';
    if(eligible.some(([,ticket])=>ticket.ticket.trim()==='會員盃獨家優惠')) {
      const hint=document.createElement('small');
      hint.textContent='會員盃獨家優惠每次抵 30 分鐘，開放打位每小時扣 2 次。';
      form.elements.ticket.after(hint);
    }
    const fields=form.elements;
    function updateTicketChoices() {
      const day=fields.date.value;
      const previous=fields.ticket.value;
      const choices=[];
      for(const [index,ticket] of eligible) {
        const expiry=String(ticket.expiry||'').trim().replaceAll('/','-').replace(/-(\d)(?=-|$)/g,'-0$1');
        if(!day||!expiry||expiry<day||ticket.valid_from>day) continue;
        const cup=ticket.ticket.trim()==='會員盃獨家優惠';
        const cost=fields.hours.valueAsNumber*(cup?2:1);
        const unit=cup?' 次':' 點';
        const short=Number(ticket.remaining)<cost;
        const label=ticket.ticket.trim()+' · 扣 '+cost+unit+' · 剩 '+ticket.remaining+unit+' · '+expiry+' 到期 · 第 '+(index+1)+' 張';
        const option=new Option(label+(short?'（餘額不足）':''),String(index));
        option.disabled=short;
        choices.push(option);
      }
      fields.ticket.replaceChildren(new Option('請選擇付款方式',''),
        new Option('POS 收現（含限定優惠，不扣券）','pos-cash'),...choices);
      fields.ticket.value=previous==='pos-cash'||choices.some(o=>!o.disabled&&o.value===previous)?previous:'';
      updatePayment();
    }
    function updatePayment() {
      const pos=fields.ticket.value==='pos-cash';
      form.querySelector('[data-pos-info]').hidden=!pos;
      const submit=form.querySelector('button[type="submit"]');
      submit.disabled=!fields.ticket.value;
      submit.textContent=pos?'確認代訂 · POS 收現，不扣券':fields.ticket.value?'確認代訂並扣券':'請先選擇付款方式';
    }
    fields.ticket.addEventListener('change',updatePayment);
    fields.date.addEventListener('input',updateTicketChoices);
    fields.hours.addEventListener('input',updateTicketChoices);
    updateTicketChoices();
    panel.append(form);
  }
  const history=document.createElement('details');
  const historyLabel=document.createElement('summary');
  historyLabel.textContent='預約紀錄';
  history.append(historyLabel);
  panel.append(history);
  const bookings=state.items.filter(item=>item.registryMember===owner).slice().reverse();
  const legacyBookings=Array.isArray(selected.legacy_booking_history)?selected.legacy_booking_history:[];
  if(!bookings.length&&!legacyBookings.length) history.append(document.createTextNode('目前沒有預約紀錄。'));
  for(const item of bookings) {
    const row=document.createElement('div');
    row.className='row';
    row.textContent=item.date+' '+clock(item.start)+'–'+clock(item.end)+' · '+courts[item.court]+
      (item.payment==='pos-cash'?' · POS 收現，未扣券'+(item.cancelledAt?' · 已取消':''):item.cancelledAt?' · 已取消，退回 '+item.refundedPoints+' 次':' · 已扣 '+item.cost+' 次');
    if(draft&&!item.cancelledAt&&at(item.date,item.start)>Date.now()) {
      const cancel=document.createElement('button');
      cancel.type='button';
      cancel.dataset.registryCancel=item.id;
      cancel.dataset.phone=selected.phone;
      cancel.textContent='取消預約';
      row.append(cancel);
    }
    history.append(row);
  }
  for(const item of legacyBookings.slice().sort((a,b)=>b.createdAt.localeCompare(a.createdAt))) {
    const row=document.createElement('p');
    row.className='row';
    row.textContent=item.date+' '+clock(item.start)+'–'+clock(item.end)+' · '+courtDisplayText(item.kind)+
      ' · '+item.historicalStatus+' · 歷史紀錄';
    history.append(row);
  }
  const checkout=document.createElement('details');
  const checkoutLabel=document.createElement('summary');
  checkoutLabel.textContent='結帳紀錄';
  checkout.append(checkoutLabel);
  panel.append(checkout);
  const orders=state.checkoutOrders.filter(order=>order.registryMember===owner).slice().reverse();
  const legacyOrders=Array.isArray(selected.legacy_checkout_history)?selected.legacy_checkout_history:[];
  if(!orders.length&&!legacyOrders.length) checkout.append(document.createTextNode('目前沒有結帳紀錄。'));
  for(const order of orders) {
    const row=document.createElement('p');
    row.className='row';
    row.textContent=order.createdAt.slice(0,10)+' · '+order.ids.map(ticketName).join('、')+
      ' · '+money(order.total)+' · '+orderStatus(order);
    checkout.append(row);
  }
  for(const order of legacyOrders.slice().sort((a,b)=>b.createdAt.localeCompare(a.createdAt))) {
    const row=document.createElement('p');
    row.className='row';
    row.textContent=order.createdAt.slice(0,10)+' · '+courtDisplayText(order.historicalDetail)+' · '+money(order.total)+
      ' · '+order.historicalStatus+' · 歷史紀錄';
    checkout.append(row);
  }
  return true;
}
const registryBookingIds=new Map();
async function submitRegistryBooking(body) {
  if(pending) return;
  if(await sharedAction('/desk/member-booking',body)) {
    registryBookingIds.delete(body.phone);
    registrySearch.query='';
    renderMemberLookup();
    announce(body.action==='cancel'?'已取消預約。':body.payment==='pos-cash'?'代訂成功，未扣券。請在 POS 完成收現。':'代訂成功，已扣除計次券。');
  }
}
get('member-lookup-detail').addEventListener('submit',async event=>{
  const form=event.target;
  if(form.dataset.lessonCharge) {
    event.preventDefault();
    if(role()!=='desk') return;
    const button=form.querySelector('button');
    if(button.disabled) return;
    const output=form.querySelector('[role="status"]');
    const phone=form.dataset.lessonPhone;
    const index=Number(form.elements.ticket.value);
    const ticket=registrySearch.records.find(member=>member.phone===phone)?.tickets[index];
    if(!ticket) return;
    button.disabled=true;
    try {
      const response=await fetch('/desk/lesson-charge',{
        method:'POST',headers:{'Content-Type':'application/json'},
        body:JSON.stringify({phone,id:form.dataset.lessonCharge,index,name:ticket.ticket})
      });
      if(response.status===401) return location.replace('/desk/lookup');
      const result=await response.json();
      if(!response.ok) { output.textContent=result.error; return; }
      registrySearch.query='';
      await syncState();
      if(staffPage==='member-lookup') renderMemberLookup();
      announce('已扣 1 堂。');
    } catch {
      output.textContent='暫時無法確認是否已扣堂，請重新查詢。';
    } finally {
      button.disabled=false;
    }
    return;
  }
  if(form.dataset.ticketExpiryPhone) {
    event.preventDefault();
    if(role()==='desk') await submitTicketExpiry(form);
    return;
  }
  const bindingPhone=form.dataset.lineBindingPhone;
  if(bindingPhone) {
    event.preventDefault();
    if(role()!=='desk') return;
    const button=form.querySelector('button');
    const status=form.querySelector('[role="status"]');
    button.disabled=true;
    try {
      const response=await fetch('/desk/line-binding',{
        method:'POST',headers:{'Content-Type':'application/json'},
        body:JSON.stringify({phone:bindingPhone,code:form.elements.code.value.trim()})
      });
      if(response.status===401) return location.replace('/desk/lookup');
      const result=await response.json();
      status.textContent=response.ok?'已完成 LINE 綁定。':result.error;
      if(response.ok) form.reset();
    } catch {
      status.textContent='暫時無法確認綁定結果。';
    } finally {
      button.disabled=false;
    }
    return;
  }
  const phone=form.dataset.registryBooking;
  if(!phone||role()!=='desk'||pending) return;
  event.preventDefault();
  const {date,ticket,court,start,hours}=Object.fromEntries(new FormData(form));
  if(!ticket) return announce('請選擇付款方式。');
  const draft=[date,ticket,court,start,hours].join('/');
  const previous=registryBookingIds.get(phone);
  const id=previous?.draft===draft?previous.id:crypto.randomUUID();
  registryBookingIds.set(phone,{id,draft});
  submitRegistryBooking({action:'book',phone,id,date,...(ticket==='pos-cash'?{payment:ticket}:{ticket:Number(ticket)}),court:Number(court),
    start:Number(start),hours:Number(hours)});
});
get('member-lookup-detail').addEventListener('click',event=>{
  const button=event.target.closest('[data-registry-cancel]');
  if(!button||pending||role()!=='desk') return;
  const pos=state.items.some(item=>item.id===button.dataset.registryCancel&&item.payment==='pos-cash');
  if(confirm(pos?'確定取消 POS 收現預約？若已收款，請另至 POS 處理退款。':'確定取消這筆球位預約？距開始至少 24 小時會退回原券。')) {
    submitRegistryBooking({action:'cancel',phone:button.dataset.phone,id:button.dataset.registryCancel});
  }
});
function renderMemberLookup() {
  const query=get('member-lookup-search').value.trim();
  const results=selectableMembers.map((name,id)=>({name,id})).filter(({name})=>name.includes(query));
  if(!results.some(({id})=>id===lookupMember)) lookupMember=undefined;
  const list=get('member-lookup-results');
  list.innerHTML=results.map(({name,id})=>
    '<button type="button" data-lookup-member="'+id+'" aria-pressed="'+(id===lookupMember)+
    '" aria-controls="member-lookup-detail">'+name+'</button>').join('');
  const detail=get('member-lookup-detail');
  const hasRegistryDetail=renderRegistryMatches(query,list,detail);
  if(!list.childElementCount) list.textContent=signedInDesk&&query.length<2?'輸入至少 2 個字元，可查詢會員名單。':'找不到符合的會員。';
  if(hasRegistryDetail) return;
  detail.hidden=lookupMember===undefined;
  if(detail.hidden) {
    detail.replaceChildren();
    return;
  }

  const member=lookupMember;
  const orders=state.checkoutOrders.filter(order=>order.member===member).reverse();
  const plan=state.memberships[member];
  const planPurchases=orders.filter(order=>order.confirmedAt&&order.ids.some(id=>membershipTicketIds.has(id)));
  detail.innerHTML='<section class="panel"><h2>'+members[member]+'</h2>'+
    '<dl class="ticket-facts"><div><dt>計次券餘額</dt><dd>'+state.points[member]+' 點</dd></div>'+
    '<div><dt>剩餘課程堂數</dt><dd>'+state.lessons[member]+' 堂</dd></div>'+
    '<div><dt>彈性團班餘額</dt><dd>'+flexiblePointBalance(member)+' 點</dd></div>'+
    '<div><dt>球位會員方案</dt><dd>'+membershipLabel(member)+'</dd></div>'+
    (plan?'<div><dt>購買日期</dt><dd>'+(plan.purchasedOn||'未記錄')+'</dd></div>'+
      '<div><dt>方案生效日</dt><dd>'+plan.from+'</dd></div>':'')+'</dl></section>'+
    (planPurchases.length?'<section class="panel"><h2>球位方案購買紀錄</h2>'+
      planPurchases.map(order=>'<div class="row"><strong>'+order.ids.filter(id=>membershipTicketIds.has(id)).map(ticketName).join('、')+
        '</strong><p>下單日 '+order.createdAt.slice(0,10)+' · 確認收款日 '+order.confirmedAt.slice(0,10)+'</p></div>').join('')+'</section>':'')+
    deskRentalForm(member)+courseExpiryContent(member)+rentalCreditsContent(member)+topUpAccountContent(member)+
    memberBookingHistory(false,member)+memberBookingHistory(true,member)+
    '<section class="panel"><h2>結帳紀錄</h2>'+
    (orders.length?orders.map(order=>'<div class="row"><strong>'+order.ids.map(ticketName).join('、')+
      '</strong><p>'+order.createdAt.slice(0,10)+' · '+money(order.total)+' · '+orderStatus(order)+'</p>'+
      (order.confirmedAt?'<p>'+paymentSummary(order)+'</p>':'')+
      (order.ichefReference?'<p>iCHEF 單號 '+escapeHtml(order.ichefReference)+'</p>':'')+'</div>').join(''):'<p>目前沒有訂單。</p>')+'</section>';
}
get('member-lookup-search').addEventListener('input',()=>{
  registryRentalDraft=undefined;
  selectedRegistryPhone=undefined;
  renderMemberLookup();
});
get('member-lookup-results').addEventListener('click',event=>{
  if(role()!=='desk') return;
  registryRentalDraft=undefined;
  const registryButton=event.target.closest('[data-registry-phone]');
  selectedRegistryPhone=registryButton?.dataset.registryPhone;
  if(registryButton) {
    lookupMember=undefined;
    renderMemberLookup();
    get('member-lookup-results').querySelector('[aria-pressed="true"]')?.focus();
    return;
  }
  const button=event.target.closest('[data-lookup-member]');
  if(!button||role()!=='desk') return;
  lookupMember=Number(button.dataset.lookupMember);
  renderMemberLookup();
  get('member-lookup-results').querySelector('[aria-pressed="true"]').focus();
});
const schedulingFrame=get('student-scheduling').querySelector('iframe');
let schedulingResize;
schedulingFrame.addEventListener('load',()=>{
  schedulingResize?.disconnect();
  const content=schedulingFrame.contentDocument?.querySelector('main');
  if(!content) return;
  const resize=()=>{ schedulingFrame.style.height=Math.ceil(content.getBoundingClientRect().height+16)+'px'; };
  resize();
  if(typeof ResizeObserver!=='undefined') {
    schedulingResize=new ResizeObserver(resize);
    schedulingResize.observe(content);
  }
  if(new URL(schedulingFrame.contentWindow.location.href).searchParams.get('saved')==='1') syncState();
});
function selectStaffPage(event) {
  const button=event.target.closest('[data-page]');
  if(!button) return;
  registryRentalDraft=undefined;
  const wasScheduling=staffPage==='student-scheduling';
  staffPage=button.dataset.page;
  announce('');
  refresh();
  if(wasScheduling&&staffPage!=='student-scheduling') syncState();
}
get('staff-menu').addEventListener('click',selectStaffPage);
get('booking-sections').addEventListener('click',selectStaffPage);
get('demo-member').value=String(demoMember);
get('demo-member').onchange=event=>{
  demoMember=Number(event.target.value);
  accountSection='';
  sessionStorage.setItem('unigo-member',String(demoMember));
  cart=[];
  acceptedCheckoutTerms.clear();
  sessionStorage.removeItem('unigo-cart');
  orderDraft=undefined;
  refresh();
};
const adultStartDrafts=new Map();
const adultStartMessages=new Map();
function showAdultStartMessage(id,message) {
  adultStartMessages.set(id,message);
  const output=get('adult-start-feedback-'+id);
  if(output) output.textContent=message;
}
const escapeHtml=value=>String(value).replace(/[&<>"']/g,ch=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'})[ch]);
const refundDrafts=new Map();
function refundForm(order) {
  if(!order.confirmedAt) return '';
  const refunded=(order.refunds||[]).reduce((sum,item)=>sum+item.amount,0);
  if(!receivedAmount(order)) return '';
  if(refunded>=receivedAmount(order)) return '<p>已全額退款 '+money(refunded)+'</p>';
  const draft=refundDrafts.get(order.id);
  return '<details class="refund-details"'+(draft?' open':'')+'><summary>登記退款</summary>'+
    '<form class="refund-form" data-order="'+order.id+'"><label>退款日期<input type="date" name="date" min="'+order.confirmedAt.slice(0,10)+
    '" max="'+taipei(new Date())+'" required value="'+escapeHtml(draft?.date??taipei(new Date()))+'"></label>'+
    '<label>退款金額（NT$）<input type="number" name="amount" min="1" max="'+(receivedAmount(order)-refunded)+'" step="1" required value="'+escapeHtml(draft?.amount??'')+'"></label>'+
    '<label class="wide">退款原因<input name="reason" maxlength="200" required value="'+escapeHtml(draft?.reason??'')+'"></label>'+
    '<p class="wide hint">已登記退款 '+money(refunded)+'。請在實際退款後登記。</p>'+
    '<button class="primary wide" type="submit">儲存退款紀錄</button></form></details>';
}
const reportFilters={kind:'finance',from:'',to:''};
function coachLessonReport(inRange) {
  const now=Date.now();
  const classes=state.items.filter(item=>!item.cancelledAt&&isClass(item.kind)&&inRange(item.date));
  const rows=coaches.map((name,id)=>{
    const assigned=classes.filter(item=>item.coach===id);
    const ended=assigned.filter(item=>at(item.date,item.end)<=now);
    const deducted=ended.filter(item=>item.charged?.length);
    return [name,assigned.length,ended.length,ended.reduce((sum,item)=>sum+item.end-item.start,0),
      deducted.length,deducted.reduce((sum,item)=>sum+item.charged.length,0)];
  });
  return {
    filename:'教練堂數', headers:['教練','排課堂數','時段已結束堂數','時段已結束時數','已確認扣堂的課程數','學員實扣堂數'],
    rows,
    summary:'排課 '+classes.length+' 堂 · 時段已結束 '+rows.reduce((sum,row)=>sum+row[2],0)+' 堂',
    note:'每筆排課算 1 堂，2 小時課程另計為 2 小時。彈性團班預約時扣點，仍計入排課與已結束堂數。'
  };
}
function revenueReport(rows) {
  const daily=new Map();
  for(const [date,kind,,,,amount] of rows) {
    if(kind==='待確認匯款') continue;
    if(!daily.has(date)) daily.set(date,[date,0,0,0]);
    const day=daily.get(date);
    if(kind==='實收') day[1]+=amount;
    else day[2]+=amount;
    day[3]=day[1]-day[2];
  }
  const totals=[...daily.values()].reduce(([paid,refunded],[,income,refund])=>[paid+income,refunded+refund],[0,0]);
  return {
    filename:'營業額', headers:['日期','實收（NT$）','退款（NT$）','淨收（NT$）'],
    rows:[...daily.values()],
    summary:'實收 '+money(totals[0])+' · 退款 '+money(totals[1])+' · 淨收 '+money(totals[0]-totals[1]),
    note:'依確認收款日及退款日期分日統計。待確認匯款列在收款對帳。'
  };
}
const financialAccounts={rental:'球位帳',courses:'課程帳'};
const ticketAccount=id=>/^(private-|pair-|flex-|adult-group$)/.test(id)?'courses':'rental';
function orderAccountShare(order,account) {
  const ids=order.ids.filter(id=>ticketAccount(id)===account);
  if(!ids.length) return null;
  if(ids.length===order.ids.length) return order;
  const catalogValue=products=>products.reduce((sum,id)=>sum+(ticketsById.get(id)?.[5]??0),0);
  const courseIds=order.ids.filter(id=>ticketAccount(id)==='courses');
  const catalogTotal=catalogValue(order.ids);
  const courseWeight=catalogTotal?catalogValue(courseIds)/catalogTotal:courseIds.length/order.ids.length;
  const allocate=(total,courseAmount)=>account==='courses'?courseAmount:total-courseAmount;
  const originalCourse=Math.round(order.total*courseWeight);
  const paid=receivedAmount(order);
  const paidCourse=Math.min(originalCourse,Math.max(paid-(order.total-originalCourse),Math.round(paid*courseWeight)));
  let refunded=0;
  let refundedCourse=0;
  const refunds=(order.refunds??[]).map(entry=>{
    refunded+=entry.amount;
    const courseTotal=paid?Math.round(refunded*paidCourse/paid):0;
    const amount=allocate(entry.amount,courseTotal-refundedCourse);
    refundedCourse=courseTotal;
    return {...entry,amount};
  }).filter(entry=>entry.amount>0);
  return {...order,ids,total:allocate(order.total,originalCourse),
    receivedAmount:allocate(paid,paidCourse),refunds};
}
function reportData() {
  const inRange=date=>(!reportFilters.from||date>=reportFilters.from)&&(!reportFilters.to||date<=reportFilters.to);
  if(reportFilters.kind==='coach') return coachLessonReport(inRange);
  if(reportFilters.kind==='booking-history') {
    const events=(state.bookingHistory??[]).filter(event=>inRange(event.at.slice(0,10))).reverse();
    return {
      filename:'預約異動紀錄', headers:['操作時間','異動','預約編號','異動前人員','異動後人員','異動前','異動後','計次券點數異動'],
      rows:events.map(({at:stamp,action,before,after})=>[stamp,action,(after??before).id,
        bookingSnapshotMembers(before).map(member=>members[member]).join('、'),
        bookingSnapshotMembers(after).map(member=>members[member]).join('、'),
        bookingSnapshotText(before),bookingSnapshotText(after),
        ticketChangeText(ticketUsage(before)-ticketUsage(after))]),
      summary:'共 '+events.length+' 筆異動'
    };
  }
  if(reportFilters.kind==='schedule') {
    const items=state.items.filter(item=>inRange(item.date)).sort((a,b)=>a.date.localeCompare(b.date)||a.start-b.start);
    return {
      filename:'預約紀錄', headers:['預約編號','日期','開始','結束','球位／場地','類型','教練','會員／學員','狀態','時數','付款方式'],
      rows:items.map(item=>[item.id,item.date,clock(item.start),clock(item.end),courts[item.court],bookingKindLabel(item.kind),
        coaches[item.coach]||'',item.kind==='場租'?(item.registryName||members[item.member]):(item.students||[]).map(id=>members[id]).join('、'),
        bookingStatus(item,Date.now()),item.end-item.start,item.payment==='pos-cash'?'POS 收現':item.payment==='registry-ticket'?'扣券':'']),
      summary:'共 '+items.length+' 筆 · 含取消 '+items.filter(item=>item.cancelledAt).length+' 筆'
    };
  }
  const account=Object.hasOwn(financialAccounts,reportFilters.kind)?reportFilters.kind:null;
  const orders=account?state.checkoutOrders.map(order=>orderAccountShare(order,account)).filter(Boolean):state.checkoutOrders;
  const rows=orders.flatMap(order=>{
    const info=[order.id,members[order.member],order.ids.map(ticketName).join('、')];
    const date=(order.confirmedAt||order.createdAt).slice(0,10);
    return [
      [date,order.confirmedAt?'實收':'待確認匯款',...info,receivedAmount(order),'',order.confirmedBy||'',
        order.confirmedAt?paymentMethodLabel(order):'',order.total,order.confirmedAt?order.total-receivedAmount(order):'',order.transferLastFive||'',order.ichefReference||''],
      ...(order.refunds||[]).map(refund=>[refund.date,'退款',...info,refund.amount,refund.reason,refund.recordedBy,'','','','',order.ichefReference||''])
    ];
  }).filter(row=>inRange(row[0])).sort((a,b)=>b[0].localeCompare(a[0]));
  if(reportFilters.kind==='revenue') return revenueReport(rows);
  const sum=kind=>rows.reduce((total,row)=>total+(row[1]===kind?row[5]:0),0);
  return {
    filename:account?financialAccounts[account]:'收款對帳', headers:['日期','類型','訂單編號','會員','品項','金額（NT$）','原因','操作人','入帳方式','訂單原價（NT$）','折讓（NT$）','匯款帳號後 5 碼',...(account==='courses'?[]:['iCHEF 單號'])],
    rows:account==='courses'?rows.map(row=>row.slice(0,-1)):rows,
    summary:'實收 '+money(sum('實收'))+' · 退款 '+money(sum('退款'))+' · 淨收 '+money(sum('實收')-sum('退款'))+
      ' · 待確認匯款 '+money(sum('待確認匯款')),
    note:account?'混合訂單依各類商品的票卡原價比例拆分收款與折讓；退款依兩帳實收比例分攤。':''
  };
}
function renderReports() {
  const report=reportData();
  const invalid=reportFilters.from&&reportFilters.to&&reportFilters.from>reportFilters.to;
  get('staff-reports').innerHTML='<form id="report-filters">'+
    select('報表類型','kind',[['finance','收款對帳'],...Object.entries(financialAccounts),['schedule','預約紀錄'],['booking-history','預約異動紀錄'],['coach','教練堂數'],['revenue','營業額']],reportFilters.kind)+
    '<label>開始日期<input type="date" name="from" value="'+reportFilters.from+'"></label>'+
    '<label>結束日期<input type="date" name="to" value="'+reportFilters.to+'"></label>'+
    '<button type="button" class="primary" data-download-report'+(invalid||!report.rows.length?' disabled':'')+'>下載 CSV</button></form>'+
    (invalid?'<p>結束日期須等於或晚於開始日期。</p>':
      '<p class="report-summary">'+report.summary+'</p>'+(report.note?'<p class="hint">'+report.note+'</p>':'')+(report.rows.length?
      '<div class="report-table"><table><thead><tr>'+report.headers.map(h=>'<th scope="col">'+h+'</th>').join('')+
      '</tr></thead><tbody>'+report.rows.map(row=>'<tr>'+row.map(cell=>'<td>'+escapeHtml(cell??'')+'</td>').join('')+'</tr>').join('')+
      '</tbody></table></div>':'<p>所選日期沒有資料。</p>'));
}
get('staff-reports').addEventListener('change',event=>{
  const field=event.target;
  if(!field.closest('#report-filters')) return;
  reportFilters[field.name]=field.value;
  renderReports();
});
get('staff-reports').addEventListener('submit',event=>event.preventDefault());
get('staff-reports').addEventListener('click',event=>{
  if(role()!=='desk'||!event.target.closest('[data-download-report]')) return;
  const report=reportData();
  const csvCell=cell=>{
    let value=String(cell??'');
    if(typeof cell==='string'&&/^[\s]*[=+@-]|^[\t\r\n]/.test(value)) value="'"+value;
    return '"'+value.replaceAll('"','""')+'"';
  };
  const csv=[report.headers,...report.rows].map(row=>row.map(csvCell).join(',')).join('\r\n');
  const url=URL.createObjectURL(new Blob(['\uFEFF',csv],{type:'text/csv;charset=utf-8'}));
  const link=document.createElement('a');
  link.href=url;
  link.download='UNIGO-'+report.filename+'-'+taipei(new Date())+'.csv';
  link.click();
  setTimeout(()=>URL.revokeObjectURL(url),1000);
});
const paymentDrafts=new Map();
function paymentForm(order,label) {
  const draft=paymentDrafts.get(order.id);
  const amount=draft?.amount??order.total;
  const methods=paymentMethods.filter(([id])=>id!=='ichef'||order.ids.every(product=>ticketAccount(product)==='rental'));
  return '<details class="refund-details"'+(draft?' open':'')+'><summary>收款與折讓</summary>'+
    '<form class="payment-form" data-order="'+order.id+'" data-total="'+order.total+'">'+
    '<label>實收金額（NT$）<input type="number" name="amount" min="0" max="'+order.total+'" step="1" required value="'+escapeHtml(amount)+'"></label>'+
    '<label>入帳方式<select name="method" required>'+options([['','請選擇'],...methods],draft?.method||'')+'</select></label>'+
    '<label class="wide" data-transfer-field'+(draft?.method==='transfer'?'':' hidden')+'>匯款帳號後 5 碼'+
    '<input type="text" name="transferLastFive" inputmode="numeric" pattern="[0-9]{5}" maxlength="5" value="'+
    escapeHtml(draft?.transferLastFive??'')+'"'+(draft?.method==='transfer'?' required':' disabled')+'></label>'+
    '<p class="wide hint" data-discount>原價 '+money(order.total)+' · 折讓 '+money(order.total-Number(amount))+'</p>'+
    '<button type="submit" class="wide primary">'+label+'</button></form></details>';
}
const pairRecipientDrafts=new Map();
const pairRecipientQueries=new Map();
function filterPairRecipients(issuance) {
  const id=issuance.dataset.courseIssuance;
  const order=state.checkoutOrders.find(order=>order.id===id);
  const picker=issuance.querySelector('[name=pairRecipient]');
  const query=(pairRecipientQueries.get(id)??'').trim().toLocaleLowerCase();
  const results=indexed(selectableMembers).filter(([id,name])=>id!==order.member&&name.toLocaleLowerCase().includes(query));
  const selected=pairRecipientDrafts.get(id)??'';
  const value=selected==='representative'||results.some(([id])=>String(id)===selected)?selected:'';
  if(!value) pairRecipientDrafts.delete(id);
  picker.innerHTML=options([['','請選擇發券方式或學員',true],['representative','一位代表持券（只發給下單會員）'],...results],value);
  issuance.querySelector('[data-pair-search-empty]').hidden=results.length>0;
}

const ordersPerPage=15;
let orderPaymentFilter='pending';
let orderSearchQuery='';
let orderPage=1;
function visibleOrders(orders, paymentFilter, query) {
  const terms=query.trim().toLocaleLowerCase().split(/\s+/).filter(Boolean);
  return orders.slice().reverse().filter(order=>{
    if(paymentFilter!=='void' && Boolean(order.confirmedAt)!==(paymentFilter==='paid')) return false;
    if(!terms.length) return true;
    const fields=[members[order.member],order.memberName,order.id,order.createdAt,order.confirmedAt,
      order.transferLastFive,order.reference,order.voidReason,order.voidedAt,...order.ids.map(ticketName)];
    const text=fields.filter(value=>value!=null).join(' ').toLocaleLowerCase();
    return terms.every(term=>text.includes(term));
  });
}

function renderOrders() {
  const panel=get('staff-orders');
  if(!get('orders-search')) {
    panel.innerHTML='<nav aria-label="付款狀態" class="member-switch">'+
      '<button type="button" data-order-payment="pending">待確認付款</button>'+
      '<button type="button" data-order-payment="paid">已付款</button>'+
      '<button type="button" data-order-payment="void">作廢紀錄</button></nav>'+
      '<label>搜尋訂單 <input type="search" id="orders-search" maxlength="100" placeholder="會員姓名、品項、訂單編號或日期"></label>'+
      '<p id="orders-count" role="status"></p><div id="orders-results"></div>'+
      '<nav id="orders-pagination" class="member-actions" aria-label="訂單分頁"></nav>';
    get('orders-search').value=orderSearchQuery;
  }
  panel.querySelectorAll('[data-order-payment]').forEach(button=>{
    button.setAttribute('aria-pressed',String(button.dataset.orderPayment===orderPaymentFilter));
  });
  const orders=orderPaymentFilter==='void'?(state.voidedOrders||[]):state.checkoutOrders;
  const matches=visibleOrders(orders,orderPaymentFilter,orderSearchQuery);
  const pages=Math.max(1,Math.ceil(matches.length/ordersPerPage));
  orderPage=Math.min(orderPage,pages);
  const pageOrders=matches.slice((orderPage-1)*ordersPerPage,orderPage*ordersPerPage);
  get('orders-count').textContent='共 '+matches.length+' 筆訂單';
  get('orders-pagination').innerHTML=pages>1?
    '<button type="button" data-order-page="-1"'+(orderPage===1?' disabled':'')+'>上一頁</button>'+
    '<span>第 '+orderPage+'／'+pages+' 頁</span>'+
    '<button type="button" data-order-page="1"'+(orderPage===pages?' disabled':'')+'>下一頁</button>':'';
  get('orders-results').innerHTML=pageOrders.length?
    pageOrders.map(order=>{
      if(order.voidedAt) {
        return '<div class="row"><strong>'+escapeHtml(order.memberName||members[order.member]||'會員')+' · '+money(order.total)+'</strong>'+
          '<p>訂單編號 '+escapeHtml(order.id)+'</p><p>'+order.ids.map(ticketName).map(escapeHtml).join('、')+'</p>'+
          '<p>作廢時間 '+escapeHtml(order.voidedAt.slice(0,16).replace('T',' '))+'</p>'+
          '<p>作廢原因：'+escapeHtml(order.voidReason)+'</p></div>';
      }
      const label=order.registryMember?'確認收款並發券':order.ids.every(id=>id.startsWith('rental-'))?'確認收款並發券':'確認收款';
      const hasCourses=order.pendingItems?.some(id=>/^(private-|pair-|flex-|adult-group$)/.test(id));
      const needsPair=order.pendingItems?.some(id=>id.startsWith('pair-'));
      const issueButton=order.confirmedAt&&hasCourses
        ?'<div data-course-issuance="'+order.id+'">'+(needsPair?
          '<p>第一位學員：'+members[order.member]+'（下單會員）</p>'+
          '<label>搜尋第二位學員 <input type="search" data-pair-recipient-search placeholder="輸入姓名或部分姓名"></label>'+
          select('第二位學員或代表持券','pairRecipient',[],'')+
          '<p class="hint" data-pair-search-empty role="status" hidden>找不到符合姓名的學員。</p>':'')+
          '<button type="button" class="primary" data-issue-courses="'+order.id+'">'+
          (needsPair?'發放一對二票卡':'發放票卡')+'</button></div>':'';
      const adultStartForm=order.registryIssuedAt?'<p>已發放至會員帳戶</p>':order.source==='member-shop'
        ?'<p>正式會員訂單，請於收款後核對會員與應發課券。</p>'
        :order.courseIssuedAt&&order.ids.includes('adult-group')
        ?'<form class="adult-start" data-order="'+order.id+'" novalidate><label>成人團班首次上課日期（可先填預定日期）'+
          '<input type="date" name="firstClass" value="'+(adultStartDrafts.get(order.id)??order.adultFirstClass??'')+'" required></label>'+
          '<button type="submit" class="primary">儲存首次上課日期</button>'+
          '<p class="wide membership-feedback" role="status" id="adult-start-feedback-'+order.id+'"></p></form>'+
          (order.adultFirstClass?'<p>已儲存首次上課日期：'+order.adultFirstClass+' · 票卡可使用至 '+courseExpiry(order,'adult-group')+'</p>':''):
          order.ids.includes('adult-group')?'<p>請先確認收款並發放票卡，再設定首次上課日期。</p>':'';
      const issuedRecord=order.courseIssuedAt
        ?'<p>票卡發放 · '+order.courseIssuedBy+' · '+order.courseIssuedAt.slice(0,16).replace('T',' ')+'</p>'+
          (order.pairRecipient!==undefined?'<p>一對二已發給 '+members[order.member]+'、'+members[order.pairRecipient]+
            '，各 '+order.pairIssuedLessons+' 堂。</p>':order.pairRepresentative?
            '<p>一對二由 '+members[order.member]+' 代表持券，共 '+order.pairIssuedLessons+' 堂。</p>':''):'';
      return '<div class="row"><strong>'+escapeHtml(order.memberName||members[order.member]||'會員')+' · '+money(order.total)+'</strong>'+
        '<p>訂單編號 '+escapeHtml(order.id)+'</p><p>'+order.ids.map(ticketName).join('、')+'</p><p>下單時間 '+order.createdAt.slice(0,16).replace('T',' ')+'</p>'+
        '<p>'+orderStatus(order)+'</p>'+(order.confirmedAt?'<p>'+paymentSummary(order)+'</p>'+
          (order.paymentMethod==='transfer'?'<p>匯款帳號後 5 碼：'+(order.transferLastFive||'未記錄')+'</p>':'')+
          '<p>'+order.confirmedBy+' · '+order.confirmedAt.slice(0,16).replace('T',' ')+'</p>':
          paymentForm(order,label)+'<button type="button" data-void-order="'+escapeHtml(order.id)+'">作廢訂單</button>')+issueButton+issuedRecord+adultStartForm+refundForm(order)+'</div>';
    }).join(''):'<p>'+(orderSearchQuery.trim()?'找不到符合的訂單。':orderPaymentFilter==='void'?'目前沒有作廢紀錄。':orderPaymentFilter==='paid'?'目前沒有已付款訂單。':'目前沒有待確認付款的訂單。')+'</p>';
  for(const [id,message] of adultStartMessages) showAdultStartMessage(id,message);
  for(const search of get('staff-orders').querySelectorAll('[data-pair-recipient-search]')) {
    const issuance=search.closest('[data-course-issuance]');
    search.value=pairRecipientQueries.get(issuance.dataset.courseIssuance)??'';
    filterPairRecipients(issuance);
  }
}
get('staff-orders').addEventListener('input',event=>{
  if(event.target.id!=='orders-search') return;
  orderSearchQuery=event.target.value;
  orderPage=1;
  renderOrders();
});
get('staff-orders').addEventListener('click',async event=>{
  const voidButton=event.target.closest('[data-void-order]');
  if(voidButton) {
    if(pending||role()!=='desk') return;
    const id=voidButton.dataset.voidOrder;
    const reason=window.prompt('作廢訂單 '+id+'？請填寫作廢原因（最多 200 字），按確定送出。');
    if(reason===null) return;
    if(!reason.trim()||reason.trim().length>200) return warn('請填寫 1 到 200 字的作廢原因。');
    if(await sharedAction('/api/orders/void',{id,reason:reason.trim()})) {
      paymentDrafts.delete(id);
      announce('訂單已移至作廢紀錄。');
    }
    return;
  }
  const filter=event.target.closest('[data-order-payment]');
  if(filter) {
    orderPaymentFilter=filter.dataset.orderPayment;
    orderPage=1;
    renderOrders();
  }
  const pageButton=event.target.closest('[data-order-page]');
  if(pageButton&&!pageButton.disabled) {
    const direction=pageButton.dataset.orderPage;
    orderPage+=Number(direction);
    renderOrders();
    const nextFocus=get('orders-pagination').querySelector('[data-order-page="'+direction+'"]:not(:disabled)');
    (nextFocus||get('orders-search')).focus({preventScroll:true});
  }
});
get('staff-orders').addEventListener('input',event=>{
  const form=event.target.closest('.refund-form');
  if(!form) return;
  const id=form.dataset.order;
  refundDrafts.set(id,{...Object.fromEntries(new FormData(form)),receiptId:refundDrafts.get(id)?.receiptId});
});
get('staff-orders').addEventListener('submit',async event=>{
  const form=event.target;
  if(!form.matches('.refund-form')) return;
  event.preventDefault();
  if(pending||role()!=='desk') return;
  const id=form.dataset.order;
  const {date,amount,reason}=Object.fromEntries(new FormData(form));
  const receiptId=refundDrafts.get(id)?.receiptId||crypto.randomUUID();
  refundDrafts.set(id,{date,amount,reason,receiptId});
  if(await sharedAction('/api/orders/refund',{id,date,amount:Number(amount),reason,receiptId})) {
    refundDrafts.delete(id);
    renderOrders();
    announce('退款紀錄已儲存。');
  }
});
get('staff-orders').addEventListener('input',event=>{
  const form=event.target.closest('.adult-start');
  if(!form||event.target.name!=='firstClass') return;
  adultStartDrafts.set(form.dataset.order,event.target.value);
  showAdultStartMessage(form.dataset.order,'');
});
get('staff-orders').addEventListener('submit',async event=>{
  const form=event.target;
  if(!form.matches('.adult-start')) return;
  event.preventDefault();
  if(role()!=='desk') return;
  const id=form.dataset.order;
  const date=form.elements.firstClass.value;
  if(pending) return showAdultStartMessage(id,'資料同步中，請稍後再按一次。');
  if(!date) return showAdultStartMessage(id,'請先選擇首次上課日期。');
  adultStartDrafts.set(id,date);
  showAdultStartMessage(id,'儲存中…');
  form.querySelector('button[type=submit]').disabled=true;
  if(await sharedAction('/api/orders/adult-start',{id,date})) {
    adultStartDrafts.delete(id);
    showAdultStartMessage(id,'首次上課日期已儲存：'+date+'。');
  } else {
    showAdultStartMessage(id,get('status').textContent||'儲存失敗，請稍後再試。');
  }
});
get('staff-orders').addEventListener('input',event=>{
  const form=event.target.closest('.payment-form');
  if(!form) return;
  const transferring=form.elements.method.value==='transfer';
  const lastFive=form.elements.transferLastFive;
  lastFive.disabled=!transferring;
  lastFive.required=transferring;
  form.querySelector('[data-transfer-field]').hidden=!transferring;
  const draft=Object.fromEntries(new FormData(form));
  paymentDrafts.set(form.dataset.order,draft);
  const total=Number(form.dataset.total), amount=Number(draft.amount);
  form.querySelector('[data-discount]').textContent='原價 '+money(total)+' · '+
    (draft.amount!==''&&amount>=0&&amount<=total?'折讓 '+money(total-amount):'請輸入有效的實收金額');
});
get('staff-orders').addEventListener('submit',async event=>{
  const form=event.target;
  if(!form.matches('.payment-form')) return;
  event.preventDefault();
  if(pending||role()!=='desk') return;
  const id=form.dataset.order;
  const {amount,method,transferLastFive}=Object.fromEntries(new FormData(form));
  paymentDrafts.set(id,{amount,method,transferLastFive});
  if(await sharedAction(state.checkoutOrders.find(o=>o.id===id)?.registryMember?'/api/orders/collect':'/api/orders/confirm',{id,amount:Number(amount),method,transferLastFive})) {
    paymentDrafts.delete(id);
    const order=state.checkoutOrders.find(item=>item.id===id);
    orderPaymentFilter='paid';
    const confirmedIndex=visibleOrders(state.checkoutOrders,'paid',orderSearchQuery).findIndex(item=>item.id===id);
    orderPage=Math.floor(Math.max(0,confirmedIndex)/ordersPerPage)+1;
    renderOrders();
    announce(order?.issuedPoints?'收款已確認，已發放 '+order.issuedPoints+' 點計次券至 '+members[order.member]+' 的帳戶。':'收款已確認。');
  }
});
get('staff-orders').addEventListener('input',event=>{
  if(!event.target.matches('[data-pair-recipient-search]')) return;
  const issuance=event.target.closest('[data-course-issuance]');
  pairRecipientQueries.set(issuance.dataset.courseIssuance,event.target.value);
  filterPairRecipients(issuance);
});
get('staff-orders').addEventListener('change',event=>{
  if(event.target.name==='pairRecipient') {
    pairRecipientDrafts.set(event.target.closest('[data-course-issuance]').dataset.courseIssuance,event.target.value);
  }
});
get('staff-orders').addEventListener('click',async event=>{
  const button=event.target.closest('[data-issue-courses]');
  if(!button||pending||role()!=='desk') return;
  const picker=button.closest('[data-course-issuance]').querySelector('[name=pairRecipient]');
  if(picker&&!picker.value) {
    warn('請先選擇代表持券或第二位學員。');
    picker.focus();
    return;
  }
  const id=button.dataset.issueCourses;
  const representative=picker?.value==='representative';
  if(await sharedAction('/api/orders/issue-courses',{
    id,pairRepresentative:representative,pairRecipient:picker&&!representative?Number(picker.value):undefined
  })) {
    pairRecipientDrafts.delete(id);
    pairRecipientQueries.delete(id);
    announce(representative?'一對二票卡已發給代表會員。':picker?'一對二票卡已發給兩位學員。':'票卡已發放。');
  }
});
get('role').onchange=()=>{
  staffPage='calendar';
  deskScheduleDate=undefined;
  lookupMember=undefined;
  get('member-lookup-search').value='';
  get('member-lookup-detail').replaceChildren();
  blockHours.clear();
  blockMode='day';
  studentQuery='';
  view.students=[];
  view.pairMode='separate';
  view.date=role()==='member'?firstDate:taipei(new Date());
  editId=undefined;
  view.kind=role()==='coach'?'一對一':'場租';
  view.member=0;
  announce('');
  refresh();
};
get('form').onchange=changed;
get('form').addEventListener('input',event=>{
  if(event.target.name==='capacity') view.capacity=event.target.value;
  if(event.target.matches('[data-rental-member-search]')) searchRentalMembers(event.target);
  if(!event.target.matches('[data-student-search]')) return;
  studentQuery=event.target.value;
  updateStudentPicker();
});
get('form').addEventListener('keydown',event=>{
  if(event.key==='Enter'&&event.target.matches('[data-student-search], [data-rental-member-search]')) event.preventDefault();
});
get('form').onsubmit=async event=>{
  event.preventDefault();
  if(pending||revision<0) return;
  const {date,court,start,duration,coach}=view;
  const kind=role()==='member'?'場租':view.kind;
  const end=start+duration;
  const lesson=isClass(kind);
  if(signedInDesk&&!editId&&kind==='場租') return;
  const member=role()==='member'?demoMember:view.member;
  const existing=state.items.find(item=>item.id===editId);
  if(editId&&(!existing||!canEditBooking(existing,role()))) return warn('這筆預約已開始或已取消，無法改期。');
  if(existing&&role()==='coach'&&(coach!==existing.coach||kind!==existing.kind)) {
    return warn('改期時請保留原教練和課程類型。');
  }
  const [open,close]=role()==='member'?publicRentalHours(date):staffHours;
  if(role()==='desk'&&isBlock(kind)&&!editId) {
    const wholeDay=blockMode==='day';
    const dayStart=wholeDay?dayBlockStart(date):undefined;
    if(wholeDay&&dayStart===undefined) return warn('當天沒有尚未開始的時段。');
    const intervals=wholeDay?[[dayStart,close]]:[...blockHours].map(hour=>[hour,hour+1]);
    if(!intervals.length) return warn('請選擇至少一個封鎖時段。');
    if(intervals.some(([from,to])=>at(date,from)<=Date.now()||collision(date,court,from,to))) {
      refresh();
      return warn('已有預約或封鎖，請重新選擇時段。');
    }
    state.items.push(...intervals.map(([from,to])=>({
      id:crypto.randomUUID(),kind,date,court,start:from,end:to
    })));
    if(await save()) {
      blockHours.clear();
      refresh();
      const action=kind===publicPauseKind?'已暫停會員自助預約':'已封鎖';
      announce(action+' '+(wholeDay?clock(dayStart)+'–'+clock(close):intervals.length+' 個時段')+'。');
    }
    return;
  }
  const keepsOriginalTime=existing?.date===date&&existing.start===start&&existing.end===end;
  if (open===undefined||(!Number.isInteger(start)&&!keepsOriginalTime)||!Number.isFinite(start)||start<open||end>close||(at(date,start)<=Date.now()&&!(role()==='desk'&&kind==='場租'&&!editId))||
      collision(date,court,start,end,lesson?coach:undefined)) return warn('這個時段已無法使用，請重新選擇。');
  if(role()==='member'&&state.items.filter(item=>!item.cancelledAt&&item.kind==='場租'&&item.member===member&&at(item.date,item.start)>Date.now()).length>=5) {
    return warn('每位會員最多可保留 5 筆未開始的預約。');
  }
  if (lesson) {
    if(![1,2].includes(duration)&&!(existing?.kind===kind&&existing.end-existing.start===duration)) {
      return warn('每堂課可安排 1 或 2 小時。');
    }
    if(kind!=='彈性團班') {
      const count={'一對一':1,'一對二':view.pairMode==='representative'?1:2,'團體課':view.students.length}[kind];
      if(count===0||view.students.length!==count) return warn(kind+'須選擇'+(count||'至少一')+'位學員。');
    }
    const window=state.availability[coach+'/'+date];
    if(window&&(clock(start)<window[0]||clock(end)>window[1])) return warn('所選時段超出教練設定的可上課時間。');
  }
  const payment=kind==='場租'?get('form').elements.payment.value:'ticket';
  const topUp=isTopUpPayment(payment)?topUpBalances(member,editId).find(credit=>credit.payment===payment):null;
  if(isTopUpPayment(payment)&&(!topUp||court>=2||date<topUp.from||date>topUp.until||taipei(new Date())>topUp.until)) {
    return warn('這個球位或日期無法使用所選儲值專案。');
  }
  const samePlanBooking=existing?.kind==='場租'&&existing.payment==='plan'&&existing.member===member&&existing.date===date;
  if(kind==='場租'&&payment==='plan'&&!covered(member,date)&&!samePlanBooking) return warn('此日期沒有有效的會員方案。');
  const planId=kind==='場租'&&payment==='plan'?state.memberships[member]?.id:undefined;
  const previous=existing?.kind==='場租'?existing:null;
  const sameBalance=previous&&previous.member===member&&(previous.payment||'ticket')===payment&&previous.planId===planId;
  const keepCost=sameBalance&&previous.court===court&&previous.end-previous.start===duration;
  const cost=kind==='場租'?(topUp?topUp.rate*duration:keepCost?originalCost(previous):rentalCost(court,duration)):0;
  if(kind==='場租') {
    const remaining=topUp?topUp.balance:payment==='plan'?state.planPoints[planId]:state.points[member];
    const credit=sameBalance&&!topUp?originalCost(previous):0;
    if(!Number.isFinite(remaining)||remaining+credit<cost) return warn('所選預約球位方式的剩餘點數不足。');
  }
  const item={id:editId||crypto.randomUUID(),kind,date,court,start,end};
  if(previous) adjustRentalBalance(previous,originalCost(previous));
  if(kind==='場租') {
    Object.assign(item,{member,payment,planId,cost,bookingSource:role()});
    adjustRentalBalance(item,-cost);
  }
  if(kind==='彈性團班') {
    const capacity=Number(get('form').elements.capacity.value);
    const previousClass=existing?.kind===kind?existing:null;
    const students=previousClass?.students||[];
    if(!Number.isInteger(capacity)||capacity<1||capacity>4||capacity<students.length) {
      return warn('請填寫 1 至 4 人，且不能少於已預約人數。');
    }
    Object.assign(item,{coach,capacity,students,flexEnrollments:previousClass?.flexEnrollments||[]});
  } else if(lesson) {
    if(existing?.groupAbsences?.some(entry=>view.students.includes(entry.member))) {
      return warn('已請假的學員不能重新加到當天這堂課。');
    }
    Object.assign(item,{coach,students:[...view.students],groupAbsences:existing?.groupAbsences});
    if(kind==='一對二'&&view.pairMode==='representative') item.pairRepresentative=true;
  }
  if(existing) state.items[state.items.indexOf(existing)]=item;
  else state.items.push(item);
  editId=undefined;
  if(!await save(kind==='場租'?item:undefined)) return;
  if(kind==='彈性團班') view.capacity=undefined;
  announce(existing?'修改成功。':kind==='場租'?('預約成功，已扣 '+cost+' 點。'):lesson?'排課成功，場地已保留。':'時段已封鎖。');
};
document.addEventListener('click',async event=>{
  const button=event.target.closest('button');
  if(!button||pending||revision<0) return;
  const {start,blockHour,cancel,edit,add,unblock,charge}=button.dataset;
  if(blockHour!==undefined) {
    const hour=Number(blockHour);
    if(!blockHours.delete(hour)) blockHours.add(hour);
    refresh();
    get('form').querySelector('[data-block-hour="'+hour+'"]')?.focus();
    return;
  }
  if(start!==undefined) {view.start=Number(start); refresh(); return;}
  if(button.id==='stop-edit') {editId=undefined; refresh(); return;}
  else if(add!==undefined&&role()==='desk') {
    state.points[Number(add)]++;
    announce('已增加 1 點計次券。');
  } else {
    const item=state.items.find(item=>[cancel,edit,unblock,charge].includes(item.id));
    if(!item) return;
    if(cancel&&!item.cancelledAt&&role()==='member'&&item.member===demoMember&&at(item.date,item.start)>Date.now()) {
      const credit=rentalRefund(item);
      adjustRentalBalance(item,credit);
      const cancelled=new Date();
      item.cancelledAt=taipei(cancelled)+'T'+taipeiTime.format(cancelled);
      item.refundedPoints=credit;
      announce(credit?'已取消預約，退回 '+credit+' 點並釋出場地。':'已取消預約並釋出場地。');
    } else if(edit&&canEditBooking(item,role())) {
      editId=item.id;
      studentQuery='';
      view={...view,...item,students:item.students||[],pairMode:item.pairRepresentative?'representative':'separate',payment:item.payment||'ticket',duration:item.end-item.start};
      staffPage='booking';
      refresh();
      get('booking-panel').scrollIntoView({block:'start'});
      get('form').elements.date.focus({preventScroll:true});
      return;
    } else if(unblock&&role()==='desk'&&isBlock(item.kind)) {
      state.items=state.items.filter(entry=>entry!==item);
      if(editId===item.id) editId=undefined;
      announce(item.kind===publicPauseKind?'已恢復會員自助預約。':'已解除封鎖。');
    } else if(charge&&role()==='coach'&&item.coach===view.coach&&!item.charged&&at(item.date,item.end)<=Date.now()) {
      const attended=Array.from(document.querySelectorAll('[data-attendance="'+item.id+'"]:checked'),input=>Number(input.value));
      if(!attended.length) return warn('請勾選出席學員。');
      if(attended.some(id=>state.lessons[id]<1)) return warn('有學員的堂數不足。');
      attended.forEach(id=>state.lessons[id]--);
      item.charged=attended;
      announce('扣堂完成。');
    } else return;
  }
  await save();
});
document.addEventListener('submit',async event=>{
  if(event.target.matches('.membership')&&role()==='desk') {
    event.preventDefault();
    const form=event.target;
    const member=Number(form.dataset.member);
    if(pending||revision<0) return showMembershipMessage(member,'資料同步中，請稍後再按一次。');
    const {type,until,purchasedOn}=Object.fromEntries(new FormData(form));
    const from=taipei(new Date());
    if(!until) return showMembershipMessage(member,'請先填寫方案到期日。');
    if(until<from) return showMembershipMessage(member,'方案到期日須為今天或之後。');
    const current=state.memberships[member];
    if(!form.elements.purchasedOn.validity.valid) {
      return showMembershipMessage(member,'購買日期須為今天或之前。');
    }
    const samePlan=current?.type===type&&current.until===until;
    if(samePlan&&(current.purchasedOn||'')===purchasedOn) {
      return showMembershipMessage(member,'這個方案已儲存，有效至 '+until+'。');
    }
    membershipDrafts.set(member,{type,until,purchasedOn});
    showMembershipMessage(member,'儲存中…');
    form.querySelector('button[type=submit]').disabled=true;
    if(samePlan) {
      current.purchasedOn=purchasedOn;
    } else {
      const id=crypto.randomUUID();
      state.memberships[member]={id,type,from,until,purchasedOn};
      state.planPoints[id]=planQuota[type];
    }
    if(await save()) {
      membershipDrafts.delete(member);
      showMembershipMessage(member,'已儲存會員方案，有效至 '+until+'。');
    } else {
      showMembershipMessage(member,get('status').textContent||'儲存失敗，請稍後再試。');
    }
    return;
  }
  if(event.target.id!=='availability') return;
  event.preventDefault();
  if(pending||revision<0) return;
  const {date,from,to}=Object.fromEntries(new FormData(event.target));
  if(from>=to) return warn('結束時間須晚於開始時間。');
  state.availability[view.coach+'/'+date]=[from,to];
  if(await save()) announce('已儲存可上課時間。');
});
if (location.hash === '#desk-member-lookup' && get('desk-import-lookup')) {
  get('role').value = 'desk';
  staffPage = 'member-lookup';
}
function openSignedInDesk() {
  if(get('staff-member-lookup').dataset.deskSession!=='active') return;
  const picker=get('role');
  get('wallet-link').hidden=true;
  get('demo-member').replaceChildren();
  picker.value='desk';
  picker.closest('label').style.display='none';
  view.kind='場租';
  view.date=taipei(new Date());
  staffPage=location.hash==='#desk-member-lookup'?'member-lookup':'calendar';
  const logout=document.createElement('button');
  logout.type='button';
  logout.textContent='櫃檯登出';
  logout.addEventListener('click',async ()=>{
    try {
      const response=await fetch('/desk/session',{method:'DELETE'});
      if(!response.ok) throw new Error();
      location.replace('/desk/lookup');
    } catch {
      warn('登出未完成，請稍後再試。');
    }
  });
  document.querySelector('header').append(logout);
}
openSignedInDesk();
refresh();
syncState();
setInterval(()=>{
  if(!document.hidden&&staffPage!=='student-scheduling'&&!document.activeElement?.matches('input,select,textarea')) syncState();
},10000);
window.addEventListener('focus',()=>syncState());
