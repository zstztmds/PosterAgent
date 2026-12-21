'use strict';
const $=id=>document.getElementById(id);
const root='/dev/eval';
const dims={attention:'吸引力',creativity:'创意',composition:'构图',copywriting:'文案',marketing:'营销表达',adherence:'需求遵循'};
const activities={promotion:'促销',launch:'新品',holiday:'节日',brand:'品牌',recommendation:'好物推荐'};
let catalog, selected=[], pair=false, index=0, drawing=0, timer, viewing='', pending=false;
function node(tag,text,cls=''){
    const n=document.createElement(tag);
    n.textContent=text;
    n.className=cls;
    return n;
}
function error(e){
    $('error').textContent=e?.message||'';
    $('error').hidden=!e;
}
async function request(path,body){
    const res=await fetch(root+path,body?{method:'POST',headers:{'Content-Type':'application/json','X-Cover-Eval':'1'},body:JSON.stringify(body)}:{});
    if(!res.ok){
        const d=await res.json().catch(()=>({}));
        throw Error(typeof d.detail==='string'?d.detail:'读取评测数据失败，请刷新重试。');
    }
    return res.json();
}
function imageUrl(key){
    const [id,v]=key.split('@');
    return '/projects/'+id+'/versions/'+v+'/image';
}
function photo(key){
    const img=node('img','');
    img.src=imageUrl(key);
    img.alt='封面 '+key.slice(0,6)+' · 版本 '+key.split('@')[1];
    img.loading='lazy';
    return img;
}
function enlarge(key){
    $('full').src=imageUrl(key);
    $('zoom').showModal();
}
$('close').onclick=()=>$('zoom').close();
function drawHistory(){
    const history=$('history');
    history.replaceChildren(new Option('新建评测',''));
    const group=node('optgroup','');
    group.label='近期评测记录';
    for(const run of catalog.history){
        const date=new Date(run.created_at.replace(' ','T')+'Z').toLocaleString('zh-CN',{hour12:false});
        group.append(new Option((run.id===catalog.running?'进行中 · ':'')+(run.mode==='compare'?'盲评':'评分')+' · '+date,run.id));
    }
    if(!group.children.length)history.options[0].textContent='评测记录 · 暂无';
    history.append(group);
    history.value=viewing;
}
function controls(){
    const n=selected.length;
    $('guide').textContent=pair?'按选择顺序两两配对。每组须使用相同需求和商品，提交时随机交换展示顺序。':'每张封面单独评分，可多选。仅显示已生成的图集封面和独立封面。';
    $('count').textContent='已选 '+n+' 张';
    $('model').textContent=catalog.model||'未配置';
    $('single').setAttribute('aria-pressed',!pair);
    $('pair').setAttribute('aria-pressed',pair);
    const needPair=pair&&n%2;
    $('cost').textContent=!catalog.model?'请配置支持图像的评审模型。':needPair?'再选一张需求相同的封面进行盲评。':
        n?'预计调用 '+(pair?n/2:n)+' 次模型，按用量计费。预览免费。':'选择样本后可查看评测输入。';
    $('start').disabled=pending||(!catalog.running&&(!catalog.model||!n||!!needPair));
    $('start').textContent=pending?'正在提交…':catalog.running?'查看评测进度':pair?'开始盲评':'开始评测';
    $('clear').disabled=!n;
}
function drawList(){
    const list=$('samples');
    list.replaceChildren();
    if(!catalog.samples.length)list.append(node('p','没有可用封面。先在工作台生成真实封面，或勾选自己的私有作品。','hint'));
    for(const s of catalog.samples){
        const row=node('label','','sampleRow'),check=document.createElement('input');
        check.type='checkbox';
        check.checked=selected.includes(s.sample);
        check.onchange=()=>{
            if(check.checked&&selected.length>=20){check.checked=false;return error(Error('每批最多选择 20 张封面。'))}
            selected=check.checked?[...selected,s.sample]:selected.filter(k=>k!==s.sample);
            index=check.checked?selected.length-1:0;
            reset();
        };
        const info=node('div','');
        info.append(node('b',s.title||s.shop_name||s.shop),node('small',(s.shop_name||s.shop)+' · V'+s.sample.split('@')[1]+(s.has_ip?' · IP':'')));
        row.append(check,photo(s.sample),info);
        list.append(row);
    }
}
function reset(){
    error(null);
    clearTimeout(timer);
    viewing='';
    $('history').value='';
    $('report').hidden=true;
    $('preview').hidden=false;
    controls();
    preview();
}
async function preview(){
    const id=++drawing, box=$('content'),key=selected[index];
    box.replaceChildren();
    if(!key){box.append(node('p','选择封面后，可在这里核对成图与原始需求。','hint'));return}
    const split=node('div','','split'),left=node('div',''),facts=node('div','正在读取需求…','facts');
    const art=node('button','','art');
    art.title='放大查看';art.append(photo(key));art.onclick=()=>enlarge(key);
    left.append(art);
    if(selected.length>1){
        const nav=node('div','','nav'),prev=node('button','‹'),next=node('button','›');
        prev.ariaLabel='上一张';next.ariaLabel='下一张';
        prev.onclick=()=>{index=(index+selected.length-1)%selected.length;preview()};
        next.onclick=()=>{index=(index+1)%selected.length;preview()};
        nav.append(prev,node('small',(pair?'第 '+(Math.floor(index/2)+1)+' 组 · ':'')+(index+1)+' / '+selected.length),next);
        left.append(nav);
    }
    split.append(left,facts);box.append(split);
    try{
        const {brief:b,refs}=await request('/sample/'+key+'?private='+$('private').checked);
        if(id!==drawing)return;
        facts.replaceChildren();
        const line=(label,text)=>facts.append(node('h3',label),node('p',text));
        const a=b.activity;
        line('活动类型',[activities[a.poster_type]||a.poster_type,a.holiday,a.brand_theme,a.launch_date].filter(Boolean).join(' · '));
        line('初始要求',b.preference||'未填写');
        line('封面修改记录',b.cover_edits.map((text,i)=>(i+1)+'. '+text).join(' / ')||'无修改');
        if(refs)line('个人 IP',refs+' 张参考图将一同发送');
        facts.append(node('h3','商品信息 · '+b.products.length+' 款'));
        for(const p of b.products){
            const item=node('div','','item'),price=p.offer_yuan||p.selling_price_yuan||p.original_price_yuan;
            item.append(node('b',p.name+(price?' · ¥'+price:'')),node('small',p.specs?.join(' · ')||p.category));
            facts.append(item);
        }
    }catch(e){if(id===drawing)facts.textContent=e.message}
}
function displayReview(box,key,r){
    const article=node('article',''),grade=node('div','','grade'),img=photo(key);
    img.onclick=()=>enlarge(key);
    grade.append(img,node('strong',r.score+' 分'),node('span',r.verdict,'tag'),node('small',key.slice(0,8)+' · V'+key.split('@')[1]));
    article.append(grade,node('p',r.first_impression));
    for(const [k,label] of Object.entries(dims)){
        const row=node('div','','rating'),rating=r.ratings[k];
        row.append(node('span',label),node('b',rating.score+'/10'),node('span',rating.evidence));
        article.append(row);
    }
    for(const reason of r.hard_errors)article.append(node('p','硬性错误 · '+reason,'warning'));
    for(const issue of r.issues)article.append(node('p',issue.area+' · '+issue.observation+' → '+issue.suggestion));
    box.append(article);
}
function drawReport(r){
    const box=$('scores'),s=r.summary,pct=v=>Math.round(v*100)+'%';
    box.replaceChildren(node('p',r.config.model+' · '+s.successful+' / '+s.planned+' 组成功 · '+s.failed+' 组失败','hint'));
    if(r.running)box.append(node('p','正在评测，可关闭本页，稍后从评测记录中查看。'));
    else if(s.unfinished)box.append(node('p','评测中断，未完成的样本未计分。','warning'));
    if(s.successful){
        box.append(node('p','平均 '+s.mean_score+' 分 · 通过率 '+pct(s.pass_rate)+' · 硬性错误率 '+pct(s.hard_error_rate)));
        if(s.pair_rates)box.append(node('p','每组首张胜率 '+pct(s.pair_rates.first)+' · 次张胜率 '+pct(s.pair_rates.second)+' · 平局 '+pct(s.pair_rates.tie)));
        const details=node('details','');
        details.append(node('summary','各维度均分与问题统计'),node('p',Object.entries(s.dimensions).map(([k,v])=>dims[k]+' '+v).join(' · ')),node('p',Object.entries(s.issues).map(([k,v])=>k+' '+v+' 次').join(' · ')));
        box.append(details);
    }
    r.cases.forEach(({samples,result,error},i)=>{
        if(!result){if(error!=='尚未完成')box.append(node('p','第 '+(i+1)+' 组 · '+error,'warning'));return}
        if(r.mode==='compare'){
            const winner=result.winner==='tie'?'平局':result.winner===samples[0]?'首张胜出':'次张胜出';
            box.append(node('h3','第 '+(i+1)+' 组 · '+winner),node('p',result.reason));
            for(const key of samples)displayReview(box,key,result.reviews[key]);
        }else displayReview(box,samples[0],result);
    });
}
async function follow(id){
    clearTimeout(timer);
    viewing=id;
    $('history').value=id;
    $('report').hidden=false;$('preview').hidden=true;
    try{
        const r=await request('/runs/'+id+'?v=2');
        if(viewing!==id)return;
        drawReport(r);
        error(null);
        if(r.running)timer=setTimeout(()=>follow(id),1800);
        else if(catalog.running===id){catalog.running=null;controls();drawHistory()}
    }catch(e){error(e)}
}
async function load(first=false){
    catalog=await request('/data?private='+$('private').checked);
    selected=catalog.samples.length?[catalog.samples[0].sample]:[];
    index=0;
    drawList();drawHistory();reset();
    $('weights').replaceChildren();
    for(const [k,v] of Object.entries(catalog.weights)){
        const w=node('span',dims[k]);w.append(node('b',v+'%'));$('weights').append(w);
    }
    if(first&&catalog.running)follow(catalog.running);
    else if(first&&location.hash==='#latest'&&catalog.history.length)follow(catalog.history[0].id);
}
$('single').onclick=()=>{pair=false;reset()};
$('pair').onclick=()=>{pair=true;reset()};
$('private').onchange=()=>load().catch(error);
$('clear').onclick=()=>{selected=[];index=0;drawList();reset()};
$('history').onchange=()=>{error(null);if($('history').value)follow($('history').value);else reset()};
$('new').onclick=reset;
$('start').onclick=()=>{
    if(catalog.running)return follow(catalog.running);
    $('notice').textContent='将把所选 '+selected.length+' 张封面、商品与用户要求，以及关联的 IP 参考图（如有）发送至 '+catalog.model+'。预计调用 '+(pair?selected.length/2:selected.length)+' 次，按模型用量计费，不会重新生图。';
    $('confirm').showModal();
};
$('cancel').onclick=()=>$('confirm').close();
$('send').onclick=async()=>{
    if(pending)return;
    $('confirm').close();
    error(null);pending=true;controls();
    try{
        const body={mode:pair?'compare':'run',keys:selected,private:$('private').checked};
        const {id}=await request('/runs',body);
        catalog.running=id;
        catalog.history.unshift({id,created_at:new Date().toISOString().slice(0,19),mode:body.mode});
        drawHistory();
        $('scores').textContent='正在读取进度…';
        await follow(id);
        $('report').scrollIntoView({block:'nearest'});
    }catch(e){error(e)}
    finally{pending=false;controls()}
};
load(true).catch(error);
