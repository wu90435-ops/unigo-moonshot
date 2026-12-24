const courseTypes=[
  {id:'private',name:'一對一票卡',rule:'教練一對一指導，依你的程度和目標安排練習，從基本動作到揮桿調整，給你個別回饋。下單前，請先透過官方 LINE 詢問課程安排。'},
  {id:'pair',name:'一對二票卡',rule:'兩位學員由同一位教練指導，可和朋友一起練習。教練會依兩人的程度安排練習，並分別給予動作與揮桿回饋。下單前，請先透過官方 LINE 詢問課程安排。'},
  {id:'group',name:'成人團班',rule:'跟著固定班級定期上課，由教練依學員進度安排練習，逐步打好基本動作和揮桿基礎。報名前，請先透過官方 LINE 詢問開班時段。'},
  {id:'flexible',name:'彈性團班',rule:'想依自己的行程安排練習，可以到「預約 → 每日課程」選擇有空位的時段。教練由 UNIGO 統一安排，每次預約使用月費方案 1 堂或扣 9 點。'}
];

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

const ticketsById=new Map(ticketGroups.flatMap(([, , items])=>items).concat(topUpTickets).map(item=>[item[0],item]));
const priceFormat=new Intl.NumberFormat('zh-TW',{style:'currency',currency:'TWD',maximumFractionDigits:0});
const money=amount=>priceFormat.format(amount);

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
        '<p role="status" data-cart-feedback style="color:#b42318;font-weight:700">'+
        (shopCart.includes(id)?'已成功加入購物車':'')+'</p>'+
        '<button type="button" class="primary" data-cart-add="'+id+'">加入購物車</button>')+'</details>';
    }).join('')+'</div></section>').join('');
}
const rentalPurchaseNotice='<p>請直接至 MOONSHOT 櫃檯詢問與購買。</p>';

const ticketAccount=id=>/^(private-|pair-|flex-|adult-group$)/.test(id)?'courses':'rental';

function checkoutPaymentDetails() {
  return '<div class="checkout-payment"><h3>付款方式</h3><dl class="ticket-facts">'+
    '<div><dt>匯款</dt><dd><ul class="bank-details">'+
    '<li>銀行｜玉山銀行（808）</li><li>分行｜佳里分行</li>'+
    '<li>帳號｜0428-979-066999</li></ul>'+
    '<p>匯款完成後，請透過官方 LINE 傳送匯款截圖，或提供付款帳號後 5 碼，供櫃檯核對。</p></dd></div>'+
    '<div><dt>現金</dt><dd>請到現場櫃檯付款，並告知會員姓名及訂單。</dd></div></dl>'+
    '<p class="hint">收款狀態可至會員中心的「結帳紀錄」查看。課券發放請與櫃檯確認。</p></div>';
}

const shopFront = document.getElementById('member-front');
const shopStatus = document.getElementById('shop-status');
const shopStorageKey = 'unigo-member-shop-cart';
const shopPages = {home: '主頁', tickets: '票卡', booking: '預約', cart: '購物車'};

function selectedShopPage() {
  const search = new URLSearchParams(location.search);
  if (search.has('cart')) return 'cart';
  const view = search.get('view');
  return Object.hasOwn(shopPages, view) ? view : 'tickets';
}

let shopPage = selectedShopPage();
let shopCart = [];
let shopOrderId = null;
let shopReceipt = null;
let sendingOrder = false;
const shopAccepted = new Set();

try {
  const draft = JSON.parse(sessionStorage.getItem(shopStorageKey));
  if (Array.isArray(draft?.items)) {
    shopCart = [...new Set(draft.items.filter(id => ticketsById.has(id) && ticketAccount(id) === 'courses'))];
    shopOrderId = typeof draft.id === 'string' ? draft.id : null;
  }
} catch {
  // The catalog also works when the browser disables session storage.
}

function saveShopCart() {
  try {
    sessionStorage.setItem(shopStorageKey, JSON.stringify({id: shopOrderId, items: shopCart}));
  } catch {
    // Keep the current cart in memory.
  }
}

function shopTerms() {
  return [
    [needsPrivateTerms(shopCart), privateLessonTermsVersion, '個人課使用須知', privateLessonTerms],
    [shopCart.includes('adult-group'), adultGroupTermsVersion, '成人團班課程使用須知', adultGroupTerms],
    [shopCart.some(id => id.startsWith('flex-')), 'flex-group-v1', '彈性團班使用須知', flexibleGroupTerms],
  ].filter(([required]) => required);
}

function renderShop() {
  const title = shopPage === 'home' ? 'UNIGO X MOONSHOT' : shopPages[shopPage];
  document.getElementById('title').textContent = title;
  document.title = shopPages[shopPage] + '｜UNIGO X MOONSHOT';
  document.querySelectorAll('[data-shop-page]').forEach(button => {
    if (button.dataset.shopPage === shopPage) button.setAttribute('aria-current', 'page');
    else button.removeAttribute('aria-current');
  });
  if (shopPage === 'home') {
    shopFront.innerHTML =
      '<section class="panel member-intro"><div><h2>預約球位與教練課</h2>' +
      '<p>了解場地與課程，選擇適合你的票卡。</p></div><div class="member-actions">' +
      '<button type="button" data-shop-page="booking">預約服務</button>' +
      '<button type="button" class="primary" data-shop-page="tickets">查看票卡</button></div></section>' +
      '<section><h2>授課師資</h2><div class="member-grid coaches">' +
      coachProfiles.map(({name, credentials}) =>
        '<details class="panel coach-card"><summary class="coach-heading"><strong>' + name +
        '</strong></summary><ul>' + credentials.map(credential => '<li>' + credential + '</li>').join('') +
        '</ul></details>').join('') + '</div></section>' +
      '<section><h2>課程</h2><div class="member-grid">' + courseTypes.map(course =>
        '<article class="panel"><h3>' + course.name.replace('票卡', '') + '</h3><p>' +
        (course.id === 'flexible' ? '可從「預約」查看時段並報名。每次使用月費方案 1 堂或扣 9 點。' : course.rule) +
        '</p></article>').join('') + '</div></section>';
    return;
  }
  if (shopPage === 'booking') {
    shopFront.innerHTML = '<div id="shop-booking"><p role="status">正在載入可預約時段…</p></div>';
    loadBooking(new URL('/member/booking', location.origin));
    return;
  }
  if (shopPage === 'tickets') {
    shopFront.innerHTML = ticketCatalog() + legacyTopUpCatalog();
    return;
  }
  if (shopReceipt) {
    const receipt = document.createElement('section');
    receipt.className = 'panel';
    const title = document.createElement('h2');
    title.textContent = '訂單已送出，待櫃檯確認付款';
    const reference = document.createElement('p');
    reference.textContent = '訂單編號 ' + shopReceipt.id + ' · ' + money(shopReceipt.total);
    receipt.append(title, reference);
    receipt.insertAdjacentHTML('beforeend', checkoutPaymentDetails() +
      '<p><a href="/member/line">查看結帳紀錄</a></p>');
    shopFront.replaceChildren(receipt);
    return;
  }
  const total = shopCart.reduce((sum, id) => sum + ticketsById.get(id)[5], 0);
  const rows = shopCart.map(id => {
    const [, name, amount, , , price] = ticketsById.get(id);
    return '<div class="row"><strong>' + name + ' ' + amount + ' · ' + money(price) +
      '</strong> <button type="button" data-cart-remove="' + id + '">移除</button></div>';
  }).join('');
  const terms = shopTerms().map(([, version, title, details]) =>
    '<section class="checkout-terms"><h3>' + title + '</h3>' + details +
    '<p><label><input type="checkbox" style="width:auto" data-shop-terms="' + version +
    '"' + (shopAccepted.has(version) ? ' checked' : '') + '> 我已閱讀並同意</label></p></section>').join('');
  shopFront.innerHTML = shopCart.length
    ? '<section class="panel"><h2>購物車</h2>' + rows + '<p><strong>合計 ' + money(total) +
      '</strong></p>' + terms + '<button type="button" class="primary" data-shop-order>送出訂單</button>' +
      '<p>送出訂單需使用已綁定的 LINE 會員帳號。<a href="/member/line">會員登入與綁定</a></p></section>'
    : '<section class="panel"><h2>購物車</h2><p>購物車目前是空的。</p>' +
      '<button type="button" data-shop-page="tickets">查看票卡</button></section>';
  updateShopSubmit();
}

function updateShopSubmit() {
  const submit = shopFront.querySelector('[data-shop-order]');
  if (submit) submit.disabled = sendingOrder || !shopTerms().every(([, version]) => shopAccepted.has(version));
}

function bookingEndpoint(value) {
  const url = new URL(value, location.origin);
  return url.origin === location.origin && url.pathname === '/member/booking' ? url : null;
}

async function loadBooking(url, options = {}, focusFeedback = false) {
  const container = document.getElementById('shop-booking');
  if (!container || container.getAttribute('aria-busy') === 'true') return;
  container.setAttribute('aria-busy', 'true');
  try {
    const response = await fetch(url, {
      ...options,
      credentials: 'same-origin',
      headers: {Accept: 'text/html'}
    });
    if (!bookingEndpoint(response.url)) throw new Error('Unexpected reservation response');
    const page = new DOMParser().parseFromString(await response.text(), 'text/html');
    const content = page.getElementById('member-booking-content');
    if (!content) throw new Error('Missing reservation content');
    if (!container.isConnected) return;
    container.replaceChildren(content);
    if (focusFeedback) {
      const feedback = container.querySelector('[role="alert"], [role="status"]')
        || container.querySelector('h2, nav');
      if (feedback) {
        feedback.tabIndex = -1;
        feedback.focus({preventScroll: true});
        feedback.scrollIntoView({block: 'nearest'});
      }
    }
  } catch {
    if (!container.isConnected) return;
    const feedback = document.createElement('p');
    feedback.setAttribute('role', 'alert');
    feedback.textContent = options.method === 'POST'
      ? '暫時無法確認結果。請先查看預約紀錄，或重新查詢時段。'
      : '預約時段暫時無法載入，請重試。';
    container.querySelector('[data-booking-load-error]')?.remove();
    const recovery = document.createElement('div');
    recovery.dataset.bookingLoadError = '';
    const retry = document.createElement('a');
    retry.href = url.href;
    retry.textContent = '重新查詢時段';
    recovery.append(feedback, retry);
    if (container.querySelector('#member-booking-content')) container.prepend(recovery);
    else container.replaceChildren(recovery);
  } finally {
    container.removeAttribute('aria-busy');
  }
}

shopFront.addEventListener('click', event => {
  const link = event.target.closest('#shop-booking a[href]');
  if (!link) return;
  const url = bookingEndpoint(link.href);
  if (!url) return;
  event.preventDefault();
  loadBooking(url, {}, true);
});

shopFront.addEventListener('submit', event => {
  const form = event.target;
  if (!form.closest('#shop-booking')) return;
  const url = bookingEndpoint(form.getAttribute('action') || '/member/booking');
  if (!url) return;
  event.preventDefault();
  const fields = new URLSearchParams(new FormData(form));
  if (form.method.toUpperCase() === 'POST') {
    loadBooking(url, {method: 'POST', body: fields}, true);
  } else {
    url.search = fields.toString();
    loadBooking(url, {}, true);
  }
});

shopFront.addEventListener('change', event => {
  const filters = event.target.closest('#shop-booking form[data-booking-filters]');
  if (filters) {
    if (filters.checkValidity()) filters.requestSubmit();
    return;
  }
  const version = event.target.dataset.shopTerms;
  if (!version) return;
  if (event.target.checked) shopAccepted.add(version);
  else shopAccepted.delete(version);
  updateShopSubmit();
});

document.addEventListener('click', async event => {
  const button = event.target.closest('button');
  if (!button || sendingOrder) return;
  const {shopPage: nextPage, cartAdd, cartRemove} = button.dataset;
  if (button.hasAttribute('data-member-link')) {
    location.assign('/member/line');
  } else if (nextPage && Object.hasOwn(shopPages, nextPage)) {
    if (shopPage !== nextPage) {
      shopPage = nextPage;
      const path = nextPage === 'tickets' ? '/member/shop' : '?view=' + nextPage;
      history.pushState(null, '', path);
    }
    shopStatus.textContent = '';
    renderShop();
    window.scrollTo(0, 0);
  } else if (cartAdd && ticketsById.has(cartAdd) && ticketAccount(cartAdd) === 'courses') {
    const alreadyAdded = shopCart.includes(cartAdd);
    if (!alreadyAdded) {
      shopCart.push(cartAdd);
      shopOrderId = null;
      shopReceipt = null;
      saveShopCart();
    }
    button.previousElementSibling.textContent = alreadyAdded ? '這項課程已在購物車' : '已成功加入購物車';
  } else if (cartRemove) {
    shopCart = shopCart.filter(id => id !== cartRemove);
    shopOrderId = null;
    saveShopCart();
    renderShop();
  } else if (button.hasAttribute('data-shop-order')) {
    shopOrderId ??= crypto.randomUUID();
    saveShopCart();
    sendingOrder = true;
    updateShopSubmit();
    shopStatus.textContent = '正在送出訂單…';
    try {
      const response = await fetch('/member/shop/orders', {
        method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({id: shopOrderId, products: shopCart, terms: [...shopAccepted]})
      });
      const result = await response.json();
      if (!response.ok) throw new Error(result.error);
      shopReceipt = result;
      shopCart = [];
      shopOrderId = null;
      shopAccepted.clear();
      saveShopCart();
      shopStatus.textContent = '';
      renderShop();
    } catch (error) {
      shopStatus.textContent = error.message === 'Failed to fetch'
        ? '連線中斷。請先查看結帳紀錄，或保留目前購物車重試。'
        : error.message;
    } finally {
      sendingOrder = false;
      updateShopSubmit();
    }
  }
});

window.addEventListener('popstate', () => {
  shopPage = selectedShopPage();
  shopStatus.textContent = '';
  renderShop();
});

renderShop();
