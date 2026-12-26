// 強勢排名、市場寬度、產業熱力圖、量化關係。資料:data/market.json
(()=>{
const F={r5:'近 5 日漲跌 %',r20:'近 20 日漲跌 %',pre5:'前 5 日漲跌 %(不含今日)',chg:'今日漲跌 %',bias:'偏離 200MA %',vr:'5 日均量 ÷ 前 20 日均量',f5p:'外資 5 日買超占量 %',t5p:'投信 5 日買超占量 %',m5:'融資 5 日增減 %',
 lag_r20:'5 日前的 20 日漲跌 %',lag_r5:'5 日前的 5 日漲跌 %',lag_bias:'5 日前的偏離 200MA %',lag_vr:'5 日前的量能倍數'};
const PRE=[['前 5 日 × 今日','pre5','chg'],['動能 → 之後 5 日','lag_r20','r5'],['200MA 乖離 → 之後 5 日','lag_bias','r5'],['量能 → 之後 5 日','lag_vr','r5'],['外資買超 × 近 5 日','f5p','r5'],['投信買超 × 近 5 日','t5p','r5']];
const V=i=>$('v-'+i),med=a=>{a=[...a].sort((x,y)=>x-y);const n=a.length;return n?(a[(n-1)>>1]+a[n>>1])/2:0},p2=x=>x==null?'—':sg(x,2)+'%',css=n=>getComputedStyle(document.documentElement).getPropertyValue(n).trim();
const yi=x=>(x/1e8).toLocaleString(undefined,{maximumFractionDigits:x<1e9?1:0})+' 億',opts=(o,s)=>o.map(([v,t])=>`<option value="${esc(v)}"${v==s?' selected':''}>${esc(t)}</option>`).join('');
let M,view='screen',done={},redraw=null;
// ---- 散布圖 ----
function scatter(box,P,o){box.innerHTML='<canvas role="img"></canvas><div class="tip"></div>';const cv=box.firstChild,tip=box.lastChild;cv.setAttribute('aria-label',o.label);let pts=[],hot=null;
 const paint=()=>{const w=cv.clientWidth,h=cv.clientHeight,d=devicePixelRatio||1;if(!w)return;cv.width=w*d;cv.height=h*d;const g=cv.getContext('2d');g.scale(d,d);
  const L=48,R=12,T=12,B=42,rx=o.x||ext(P.map(p=>p.x)),ry=o.y||ext(P.map(p=>p.y)),X=v=>L+(v-rx[0])/(rx[1]-rx[0])*(w-L-R),Y=v=>h-B-(v-ry[0])/(ry[1]-ry[0])*(h-T-B);
  g.font='12px system-ui,sans-serif';g.lineWidth=1;g.fillStyle=css('--sub');
  for(const v of ticks(...rx)){g.strokeStyle=css('--line');g.beginPath();g.moveTo(X(v),T);g.lineTo(X(v),h-B);g.stroke();g.textAlign='center';g.fillText(+v.toFixed(2),X(v),h-B+16)}
  for(const v of ticks(...ry)){g.strokeStyle=css('--line');g.beginPath();g.moveTo(L,Y(v));g.lineTo(w-R,Y(v));g.stroke();g.textAlign='right';g.fillText(+v.toFixed(2),L-6,Y(v)+4)}
  g.textAlign='center';g.fillText(o.xt,(L+w-R)/2,h-6);g.save();g.translate(11,(T+h-B)/2);g.rotate(-Math.PI/2);g.fillText(o.yt,0,0);g.restore();
  g.strokeStyle=css('--sub');for(const[a,b,c,e]of[[X(0),T,X(0),h-B],[L,Y(0),w-R,Y(0)]])if(o.zero&&a>=L&&a<=w-R&&b>=T&&b<=h-B){g.beginPath();g.moveTo(a,b);g.lineTo(c,e);g.stroke()}
  g.save();g.beginPath();g.rect(L,T,w-L-R,h-T-B);g.clip();
  pts=P.map(p=>({p,x:X(p.x),y:Y(p.y),r:p.r||3}));for(const q of pts){g.globalAlpha=q.p.a||.6;g.fillStyle=css(q.p.c||'--acc');g.beginPath();g.arc(q.x,q.y,q.r,0,7);g.fill()}
  g.globalAlpha=1;if(o.line){g.strokeStyle=css('--ink');g.lineWidth=2.5;g.beginPath();for(const[i,v]of rx.entries())g[i?'lineTo':'moveTo'](X(v),Y(o.line.a+o.line.b*v));g.stroke()}
  if(hot){g.strokeStyle=css('--ink');g.lineWidth=2;g.beginPath();g.arc(hot.x,hot.y,hot.r+3,0,7);g.stroke()}g.restore()};
 cv.onpointermove=cv.onpointerdown=e=>{const b=cv.getBoundingClientRect(),x=e.clientX-b.left,y=e.clientY-b.top;let q=null,m=196;for(const t of pts){const k=(t.x-x)**2+(t.y-y)**2;if(k<m){m=k;q=t}}if(q!==hot){hot=q;paint()}tip.style.display=q?'block':'none';if(q){tip.textContent=q.p.t;tip.style.left=Math.max(0,Math.min(q.x+12,b.width-tip.offsetWidth-4))+'px';tip.style.top=Math.max(0,q.y-36)+'px'}};
 cv.onpointerleave=()=>{hot=null;tip.style.display='none';paint()};paint();redraw=paint}
const ext=a=>{let lo=Math.min(...a),hi=Math.max(...a),p=(hi-lo||1)*.05;return[lo-p,hi+p]};
function ticks(a,b){const r=(b-a)/6,m=10**Math.floor(Math.log10(r)),s=[1,2,5,10].map(k=>k*m).find(k=>k>=r),o=[];for(let v=Math.ceil(a/s)*s;v<=b;v+=s)o.push(Math.abs(v)<s/1e6?0:v);return o}
function ols(P){const n=P.length,mx=P.reduce((s,p)=>s+p.x,0)/n,my=P.reduce((s,p)=>s+p.y,0)/n;let xx=0,yy=0,xy=0;for(const p of P){xx+=(p.x-mx)**2;yy+=(p.y-my)**2;xy+=(p.x-mx)*(p.y-my)}const b=xy/xx,r=xy/Math.sqrt(xx*yy);return{n,b,a:my-b*mx,r}}
const quant=(a,q)=>{a=[...a].sort((x,y)=>x-y);return a[Math.round((a.length-1)*q)]};
// ---- 量化關係 ----
const fs={x:'lag_r20',y:'r5',trim:true,ind:''};
function factor(){const E=V('factor'),xs=['pre5','r5','r20','bias','vr','f5p','t5p','m5','lag_r5','lag_r20','lag_bias','lag_vr'];
 E.innerHTML=`<div class="ctl">${PRE.map((p,i)=>`<button class="pill" data-p="${i}">${p[0]}</button>`).join('')}</div>
 <div class="ctl"><label>橫軸(因子)<select id="fx">${opts(xs.map(k=>[k,F[k]]),fs.x)}</select></label><label>縱軸<select id="fy">${opts(['chg','r5','r20','bias','vr'].map(k=>[k,F[k]]),fs.y)}</select></label><label>產業<select id="fi">${opts([['','全部'],...inds()],fs.ind)}</select></label><label class="ck"><input type="checkbox" id="ft"${fs.trim?' checked':''}>排除最極端的 1%</label></div>
 <div class="card"><h2 id="fh"></h2><p id="fn"></p><div class="stats" id="fs"></div><div class="plot" id="fp"></div></div>
 <div class="card"><h2>這個關係穩定嗎?</h2><p>每隔 5 個交易日檢查一次:當天的因子排名,和「之後 5 日漲跌」排名有多一致(Rank IC)。正值代表因子越高、之後漲越多;負值相反。忽正忽負代表不可靠。</p><div class="tw"><table><thead><tr><th>因子</th><th>平均 IC</th><th>同方向次數</th><th>t 值</th><th style="width:45%;text-align:left">近 ${M.ic.length} 期</th></tr></thead><tbody>${icRows()}</tbody></table></div>
 <p>平均 IC 絕對值在 0.03 以上、t 值絕對值超過 2,才比較值得進一步研究。這裡只納入目前成交額達 1,000 萬元、有歷史股價的股票,已下市的不在內,也沒有計入交易成本,結果會偏樂觀。</p></div>`;
 E.querySelectorAll('[data-p]').forEach(b=>b.onclick=()=>{[,fs.x,fs.y]=PRE[b.dataset.p];$('fx').value=fs.x;$('fy').value=fs.y;plot()});
 for(const[i,k]of[['fx','x'],['fy','y'],['fi','ind']])$(i).onchange=e=>{fs[k]=e.target.value;plot()};$('ft').onchange=e=>{fs.trim=e.target.checked;plot()};plot()}
function icRows(){return[['r5','近 5 日漲跌'],['r20','近 20 日漲跌'],['bias','偏離 200MA'],['vr','量能倍數']].map(([k,n])=>{const a=M.ic.map(d=>d[k]).filter(v=>v!=null);if(a.length<3)return`<tr><td>${n}</td><td colspan="4">資料不足</td></tr>`;const m=a.reduce((s,v)=>s+v,0)/a.length,sd=Math.sqrt(a.reduce((s,v)=>s+(v-m)**2,0)/(a.length-1)),same=a.filter(v=>v*m>0).length,mx=Math.max(.2,...a.map(Math.abs));
 return`<tr><td>${n}</td><td class="${cls(m)}">${sg(m,3)}</td><td>${same}/${a.length}</td><td>${(m/(sd/Math.sqrt(a.length))).toFixed(1)}</td><td><svg viewBox="0 0 240 42" preserveAspectRatio="none" role="img" aria-label="${n}各期 IC">${a.map((v,i)=>{const w=240/a.length,h=Math.abs(v)/mx*20;return`<rect x="${(i*w+1).toFixed(1)}" y="${(v>0?21-h:21).toFixed(1)}" width="${(w-2).toFixed(1)}" height="${h.toFixed(1)}" fill="var(${v>0?'--up':'--down'})"/>`}).join('')}<line x1="0" x2="240" y1="21" y2="21" stroke="var(--sub)" vector-effect="non-scaling-stroke"/></svg></td></tr>`}).join('')}
function plot(){const{x,y,ind,trim}=fs;document.querySelectorAll('[data-p]').forEach(b=>b.setAttribute('aria-pressed',PRE[b.dataset.p][1]==x&&PRE[b.dataset.p][2]==y));
 let S=M.S.filter(s=>s[x]!=null&&s[y]!=null&&(!ind||s.industry==ind));const all=S.length;
 if(trim&&S.length>=50){const a=[x,y].map(k=>[quant(S.map(s=>s[k]),.005),quant(S.map(s=>s[k]),.995)]);S=S.filter(s=>s[x]>=a[0][0]&&s[x]<=a[0][1]&&s[y]>=a[1][0]&&s[y]<=a[1][1])}
 $('fh').textContent=`${F[x]} × ${F[y]}`;const chip=x=='m5';
 if(S.length<10||x==y){$('fn').textContent=x==y?'橫軸和縱軸是同一個數值,請換一個。':'樣本不到 10 檔,無法計算。';$('fs').innerHTML='';$('fp').innerHTML='';redraw=null;return}
 const ma=Math.max(...S.map(s=>s.amount)),P=S.map(s=>({x:s[x],y:s[y],r:2.5+6*Math.sqrt(s.amount/ma),c:s[y]>0?'--up':s[y]<0?'--down':'--sub',t:`${s.name} ${s.code}  橫 ${s[x]}  縱 ${s[y]}`})),l=ols(P),r=l.r,A=Math.abs(r),t=r*Math.sqrt((l.n-2)/(1-r*r));
 if(!isFinite(r)){$('fn').textContent='這組數值沒有變化,無法計算。';$('fs').innerHTML='';$('fp').innerHTML='';redraw=null;return}
 const word=A<.1?'幾乎沒有線性關係':(A<.3?'線性關係很弱':A<.5?'有中等的線性關係':'線性關係明顯')+(r>0?',橫軸越高、縱軸傾向越高':',橫軸越高、縱軸傾向越低');
 const over=({r5:['r5','pre5','bias','r20'],r20:['r20','r5','pre5','bias','lag_r5'],bias:['r5','r20','pre5','lag_bias','lag_r20','lag_r5'],vr:[],chg:['r5','r20','bias']}[y]||[]).includes(x);
 $('fn').textContent=word+(Math.abs(t)<2?';以這個樣本數來看,可能只是巧合。':'。')+(over?' 注意:這兩個數值用到重疊的股價,本來就會相關。':'')+(x.startsWith('lag_')&&y=='r5'?' 橫軸是 5 日前就知道的數值,縱軸是之後的漲跌。這只是最近一期,請搭配下方各期結果。':over?'':' 同期的關係不代表能預測之後的漲跌。')+(chip?' 融資只涵蓋 200MA 選股的候選股,不是全市場。':'');
 $('fs').innerHTML=[['相關係數 r',sg(r,2),cls(r)],['解釋力 R²',(r*r*100).toFixed(1)+'%',''],['斜率',sg(l.b,3),''],['樣本',`${l.n} 檔`+(all>l.n?` / ${all}`:''),'']].map(([a,b,c])=>`<div>${a}<b class="${c}">${b}</b></div>`).join('');
 scatter($('fp'),P,{xt:F[x],yt:F[y],zero:1,line:l,label:`${F[x]}與${F[y]}散布圖,相關係數 ${r.toFixed(2)}`})}
const inds=()=>[...new Set(M.S.map(s=>s.industry))].sort().map(i=>[i,i]);
// ---- 法人連買 ----
const IW={x:'三大法人合計',f:'外資',t:'投信',d:'自營商'},is={w:'t',n:3,p:5,o:'s',ind:'',ma:false};
function inst(){const E=V('inst'),A=M.S.filter(s=>s.x_s!=null);
 if(!A.length){E.innerHTML='<div class="card"><p>目前還沒有法人資料,請等下一次更新完成。</p></div>';return}
 E.innerHTML=`<div class="ctl">${Object.entries(IW).map(([k,t])=>`<button class="pill" data-i="${k}">${t}</button>`).join('')}</div><div class="ctl"><label>連買至少<select id="in">${opts([1,2,3,5,7,10].map(n=>[n,n+' 天']),is.n)}</select></label><label>累計期間<select id="ip">${opts([5,10,20].map(n=>[n,'近 '+n+' 日']),is.p)}</select></label><label>排序<select id="io">${opts([['s','連買天數'],['v','累計張數'],['a','累計金額(估)']],is.o)}</select></label><label>產業<select id="ii">${opts([['','全部'],...inds()],is.ind)}</select></label><label class="ck"><input type="checkbox" id="im"${is.ma?' checked':''}>站上 200MA</label></div>
 <div class="card"><h2 id="ih"></h2><p>法人資料至 ${M.inst_date||'—'}・涵蓋 ${A.length} 檔・單位:張。正數是連買或買超,負數是連賣或賣超;連續天數最多算 40 天。</p><div class="tw" style="max-height:640px;overflow:auto"><table><thead><tr><th rowspan="2">股票</th><th rowspan="2">收盤</th><th rowspan="2">今日</th><th colspan="4" style="text-align:center">連續天數</th><th colspan="4" style="text-align:center" id="ic"></th><th rowspan="2">偏離 200MA</th></tr><tr>${['f','t','d','x','f','t','d','x'].map(k=>`<th style="text-align:right">${k=='x'?'合計':IW[k]}</th>`).join('')}</tr></thead><tbody id="ib"></tbody></table></div></div>`;
 const go=()=>{const k=is.w,c=k+is.p;E.querySelectorAll('[data-i]').forEach(b=>b.setAttribute('aria-pressed',b.dataset.i==k));$('ic').textContent=`近 ${is.p} 日累計(張)`;
  const val={s:s=>[s[k+'_s'],s[c]],v:s=>[s[c],s[k+'_s']],a:s=>[s[c]*s.close,s[k+'_s']]}[is.o],L=A.filter(s=>s[k+'_s']>=is.n&&(!is.ind||s.industry==is.ind)&&(!is.ma||s.bias>0)).sort((a,b)=>{const x=val(a),y=val(b);return y[0]-x[0]||y[1]-x[1]});
  $('ih').textContent=`${IW[k]}連買 ${is.n} 天以上・${L.length} 檔`;const n=(v,b)=>`<td class="${cls(v)}"${b?' style="font-weight:700"':''}>${v==null?'—':v.toLocaleString()}</td>`;
  $('ib').innerHTML=L.slice(0,300).map(s=>`<tr><td><b>${esc(s.name)}</b> ${s.code}<br><small style="color:var(--sub)">${s.market}・${esc(s.industry)}</small></td><td>${s.close.toLocaleString()}</td><td class="${cls(s.chg)}">${p2(s.chg)}</td>${['f','t','d','x'].map(q=>n(s[q+'_s'],q==k)).join('')}${['f','t','d','x'].map(q=>n(s[q+is.p],q==k)).join('')}<td class="${cls(s.bias)}">${p2(s.bias)}</td></tr>`).join('')||'<tr><td colspan="12">沒有符合的股票,可以把連買天數調低。</td></tr>'};
 E.querySelectorAll('[data-i]').forEach(b=>b.onclick=()=>{is.w=b.dataset.i;go()});for(const[i,k,f]of[['in','n',1],['ip','p',1],['io','o'],['ii','ind']])$(i).onchange=e=>{is[k]=f?+e.target.value:e.target.value;go()};$('im').onchange=e=>{is.ma=e.target.checked;go()};go()}
// ---- 強勢排名 ----
const ss={top:20,q:'both',ind:''};
function strong(){const S=M.S.filter(s=>s.r5!=null&&s.r20!=null),n=S.length;for(const[k,o]of[['r5','w'],['r20','m']])[...S].sort((a,b)=>a[k]-b[k]).forEach((s,i)=>s[o]=n>1?i/(n-1)*100:0);
 const E=V('strong');E.innerHTML=`<div class="ctl"><label>強勢門檻<select id="sp">${opts([[10,'前 10%'],[20,'前 20%'],[30,'前 30%']],ss.top)}</select></label><label>產業<select id="si">${opts([['','全部'],...inds()],ss.ind)}</select></label><span id="sq" style="display:flex;gap:8px;flex-wrap:wrap"></span></div>
 <div class="two"><div class="card"><h2 id="sh"></h2><p>依兩個期間中較差的名次排序,漲跌幅已還原權息</p><div class="tw" style="max-height:520px;overflow:auto"><table><thead><tr><th>股票</th><th>收盤</th><th>今日</th><th>近 5 日</th><th>近 20 日</th><th>偏離 200MA</th></tr></thead><tbody id="sb"></tbody></table></div></div>
 <div><div class="card" style="margin-top:0"><h2>強度分布</h2><p>每點一檔。越右代表 20 日越強,越上代表 5 日越強</p><div class="plot" id="spl"></div></div><div class="card"><h2>產業集中度</h2><p>各產業有多少比例是雙強(至少 5 檔的產業)</p><div id="sc"></div></div></div></div>`;
 const go=()=>{const T=100-ss.top,q=s=>s.w>=T&&s.m>=T?'both':s.w>=T?'week':s.m>=T?'month':'';const Q=[['both','雙強'],['week','只有 5 日強'],['month','只有 20 日強']];
  $('sq').innerHTML=Q.map(([k,t])=>`<button class="pill" data-q="${k}" aria-pressed="${k==ss.q}">${t} ${S.filter(s=>q(s)==k).length}</button>`).join('');$('sq').querySelectorAll('button').forEach(b=>b.onclick=()=>{ss.q=b.dataset.q;go()});
  const L=S.filter(s=>q(s)==ss.q&&(!ss.ind||s.industry==ss.ind)).sort((a,b)=>Math.min(b.w,b.m)-Math.min(a.w,a.m));$('sh').textContent=`${Q.find(x=>x[0]==ss.q)[1]}・${L.length} 檔`;
  $('sb').innerHTML=L.slice(0,200).map(s=>`<tr><td><b>${esc(s.name)}</b> ${s.code}<br><small style="color:var(--sub)">${s.market}・${esc(s.industry)}</small></td><td>${s.close.toLocaleString()}</td>${[s.chg,s.r5,s.r20,s.bias].map(v=>`<td class="${cls(v)}">${p2(v)}</td>`).join('')}</tr>`).join('')||'<tr><td colspan="6">沒有符合的股票</td></tr>';
  scatter($('spl'),S.map(s=>{const k=q(s);return{x:s.m,y:s.w,r:k?3.2:2.2,a:k?.85:.35,c:k=='both'?'--acc':k=='week'?'--warn':k=='month'?'--up':'--sub',t:`${s.name} ${s.code}  5 日 ${p2(s.r5)}  20 日 ${p2(s.r20)}`}}),{x:[-2,102],y:[-2,102],xt:'20 日強度(百分位)',yt:'5 日強度(百分位)',label:'5 日與 20 日強度分布'});
  const g={};for(const s of S){const o=g[s.industry]??=[0,0];o[1]++;if(q(s)=='both')o[0]++}$('sc').innerHTML=Object.entries(g).filter(e=>e[1][1]>=5).sort((a,b)=>b[1][0]/b[1][1]-a[1][0]/a[1][1]).slice(0,12).map(([k,[a,b]])=>`<div class="hb"><span>${esc(k)}</span><u><i style="width:${a/b*100}%"></i></u><span>${a}/${b}・${(a/b*100).toFixed(0)}%</span></div>`).join('')};
 $('sp').onchange=e=>{ss.top=+e.target.value;go()};$('si').onchange=e=>{ss.ind=e.target.value;go()};go()}
// ---- 市場寬度 ----
let bm='';
function breadth(){const A=M.S.filter(s=>s.chg!=null),S=A.filter(s=>!bm||s.market==bm),E=V('breadth');
 const card=(t,L)=>{const c=L.map(s=>s.chg),u=c.filter(v=>v>0).length,d=c.filter(v=>v<0).length,m=med(c);return`<div>${t}中位數<b class="${cls(m)}">${p2(m)}</b>漲 ${u}・平 ${c.length-u-d}・跌 ${d}</div>`};
 const B=[-7,-5,-3,-1,0,1,3,5,7],lab=['<-7','-7~-5','-5~-3','-3~-1','-1~0','0~1','1~3','3~5','5~7','≥7'],h=lab.map(()=>0);for(const s of S){let i=B.findIndex(b=>s.chg<b);h[i<0?9:i]++}const mx=Math.max(...h,1);
 const G=[['低於 -5%',-1e9,-5],['-5% 到 0%',-5,0],['0% 到 5%',0,5],['5% 以上',5,1e9]].map(([t,a,b])=>{const L=S.filter(s=>s.pre5!=null&&s.pre5>=a&&s.pre5<b);return[t,L,med(L.map(s=>s.chg))]}),bi=S.filter(s=>s.bias!=null),ab=bi.filter(s=>s.bias>0).length;
 E.innerHTML=`<div class="card"><div class="stats" style="margin:0">${card('全部',A)}${card('上市',A.filter(s=>s.market=='上市'))}${card('上櫃',A.filter(s=>s.market=='上櫃'))}<div>站上 200MA<b>${bi.length?(ab/bi.length*100).toFixed(0)+'%':'—'}</b>${ab} / ${bi.length} 檔</div></div></div>
 <div class="ctl">${[['','全部'],['上市','上市'],['上櫃','上櫃']].map(([k,t])=>`<button class="pill" data-b="${k}" aria-pressed="${k==bm}">${t}</button>`).join('')}</div>
 <div class="two"><div class="card"><h2>今日漲跌分布</h2><p>單位:%,平盤算在 0~1</p><div class="bars">${h.map((v,i)=>`<div>${v}<i style="height:${v/mx*140}px;background:var(${i>4?'--up':'--down'})"></i>${esc(lab[i])}</div>`).join('')}</div></div>
 <div class="card"><h2>跌深反彈,還是強者恆強?</h2><p>依前 5 日漲跌(不含今日)分組,看今天的表現</p><div class="tw"><table><thead><tr><th>前 5 日</th><th>上漲 / 檔數</th><th>今日中位數</th></tr></thead><tbody>${G.map(([t,L,m])=>`<tr><td>${t}</td><td>${L.filter(s=>s.chg>0).length} / ${L.length}</td><td class="${cls(m)}">${L.length?p2(m):'—'}</td></tr>`).join('')}</tbody></table></div></div></div>
 <div class="card"><h2>前 5 日強弱 × 今日表現</h2><p>圓點大小是成交額;直線是線性趨勢。</p><div class="plot" id="bp"></div></div>`;
 E.querySelectorAll('[data-b]').forEach(b=>b.onclick=()=>{bm=b.dataset.b;breadth()});const Q=S.filter(s=>s.pre5!=null);if(Q.length>9){const ma=Math.max(...Q.map(s=>s.amount)),P=Q.map(s=>({x:s.pre5,y:s.chg,r:2.5+7*Math.sqrt(s.amount/ma),c:s.chg>0?'--up':s.chg<0?'--down':'--sub',t:`${s.name} ${s.code}  前 5 日 ${p2(s.pre5)}  今日 ${p2(s.chg)}`})),l=ols(P);scatter($('bp'),P,{xt:F.pre5,yt:F.chg,zero:1,line:isFinite(l.r)?l:null,label:'前 5 日與今日漲跌散布圖'})}}
// ---- 產業熱力圖 ----
let hm='上市',hg='';
function tile(p){const k=Math.min(1,Math.abs(p)/3),a=[72,84,79],b=p>=0?[184,28,36]:[10,112,60];return`rgb(${a.map((v,i)=>Math.round(v+(b[i]-v)*(p?.18+.82*k:0)))})`}
function squarify(L,x,y,w,h){const out=[],T=L.reduce((s,d)=>s+d.v,0),K=w*h/T;let i=0;while(i<L.length){const s=Math.min(w,h);let row=[],sum=0,best=1e9;while(i+row.length<L.length){const d=L[i+row.length],n=sum+d.v*K,t=n/s,W=Math.max(...[...row,d].map(e=>{const q=e.v*K/t;return Math.max(q/t,t/q)}));if(W>best)break;best=W;row.push(d);sum=n}const t=sum/s;let o=0;for(const d of row){const q=d.v*K/t;out.push(w>=h?[d,x,y+o,t,q]:[d,x+o,y,q,t]);o+=q}if(w>=h){x+=t;w-=t}else{y+=t;h-=t}i+=row.length}return out}
function heat(){const E=V('heat'),S=M.S.filter(s=>s.chg!=null&&s.amount>0&&s.market==hm);let L;
 if(hg)L=S.filter(s=>s.industry==hg).map(s=>({k:s.code,n:s.name,v:s.amount,p:s.chg}));else{const g={};for(const s of S){const o=g[s.industry]??={k:s.industry,n:s.industry,v:0,z:0};o.v+=s.amount;o.z+=s.amount*s.chg}L=Object.values(g).map(o=>({...o,p:o.z/o.v}))}L.sort((a,b)=>b.v-a.v);const T=L.reduce((s,d)=>s+d.v,0);
 E.innerHTML=`<div class="ctl">${['上市','上櫃'].map(k=>`<button class="pill" data-h="${k}" aria-pressed="${k==hm}">${k}</button>`).join('')}${hg?'<button class="pill" id="hb">← 回到全部產業</button>':''}</div><div class="card"><h2>${hg?esc(hg):hm+'產業'}・${M.date} 收盤</h2><p>方塊大小是成交額(共 ${yi(T)}),顏色是${hg?'個股漲跌':'依成交額加權的漲跌'},3% 以上最深。${hg?'':'點產業可以看個股。'}</p><div id="tree"></div></div>`;
 const t=$('tree'),draw=()=>{t.innerHTML=L.length?squarify(L.slice(0,60),0,0,t.clientWidth,t.clientHeight).map(([d,x,y,w,h])=>{const f=Math.max(11,Math.min(24,Math.sqrt(w*h)/8,(w-14)/Math.max(4,d.n.length)));return`<button class="tile" data-k="${esc(d.k)}" title="${esc(d.n)} ${p2(d.p)},成交 ${yi(d.v)}" style="left:${x}px;top:${y}px;width:${w}px;height:${h}px;background:${tile(d.p)};font-size:${f}px">${w>42&&h>22?`<b>${esc(d.n)}</b>${h>f*2.5+10?`<span>${p2(d.p)}</span>`:''}`:''}</button>`}).join(''):'沒有資料';if(!hg)t.querySelectorAll('button').forEach(b=>b.onclick=()=>{hg=b.dataset.k;heat()})};draw();redraw=draw;
 E.querySelectorAll('[data-h]').forEach(b=>b.onclick=()=>{hm=b.dataset.h;hg='';heat()});if(hg)$('hb').onclick=()=>{hg='';heat()}}
function live(){V('live').innerHTML=`<div class="card"><h2>盤中即時熱力圖</h2><p>即時行情用的是你自己的永豐金鑰,所以只在你的電腦上執行,不會放在這個公開網站。</p><p>1. 在電腦上點兩下 tw-heatmap 資料夾裡的 start.bat<br>2. 保持黑色視窗開著,再按下面的按鈕</p><p style="margin-top:14px"><a class="pill" style="display:inline-block;text-decoration:none" href="http://127.0.0.1:8765" target="_blank" rel="noopener">打開盤中熱力圖</a></p><p>手機上無法使用。盤後想看產業表現,請用「產業熱力圖」。</p></div>`}
const R={inst,strong,breadth,heat,factor,live};
function show(v){view=v;redraw=null;document.querySelectorAll('nav button').forEach(b=>b.dataset.v==v?b.setAttribute('aria-current','page'):b.removeAttribute('aria-current'));for(const k of['screen',...Object.keys(R)])V(k).hidden=k!=v;
 if(v=='live')live();else if(v!='screen'){if(M)R[v]();else V(v).innerHTML=`<div class="card"><p>${done.err?'讀不到全市場資料,請等下一次更新完成。':'讀取中…'}</p></div>`}try{history.replaceState(0,'','#'+v)}catch{}}
document.querySelectorAll('nav button').forEach(b=>b.onclick=()=>show(b.dataset.v));
let rt;addEventListener('resize',()=>{clearTimeout(rt);rt=setTimeout(()=>redraw&&redraw(),120)});matchMedia('(prefers-color-scheme:dark)').addEventListener('change',()=>redraw&&redraw());
fetch('data/market.json',{cache:'no-cache'}).then(r=>{if(!r.ok)throw 0;return r.json()}).then(d=>{d.S=d.rows.map(r=>Object.fromEntries(d.cols.map((c,i)=>[c,r[i]])));M=d}).catch(()=>{done.err=1}).finally(()=>{const h=location.hash.slice(1);if(R[view]||R[h])show(R[view]?view:h)});
})();
