import { standalone } from './mall.js'

// The workspace stays mounted when switching tabs to preserve drafts and in-flight tasks.
export function mountStudio(mallTasks) {
const el=id=>document.getElementById(id);let catalog,mode,current,maxVersion=0,busy=false;
const params=new URLSearchParams(location.search), requested=params.get('shop')||(params.has('oauth')?'douyin':'market');
const douyin=requested==='douyin', sample=requested==='showcase-demo', showcase=douyin||sample;
document.body.classList.toggle('seafood',requested==='seafood');
let profile='',page=1;
async function api(path,body,token,signal){
    const headers={'Content-Type':'application/json'};
    if(token)headers['Idempotency-Key']=token;
    const r=await fetch(path,body===undefined?{signal}:{method:'POST',headers,body:JSON.stringify(body),signal});
    const data=await r.json();
    if(!r.ok)throw Object.assign(Error(typeof data.detail==='string'?data.detail:JSON.stringify(data.detail||data)),{status:r.status});
    return data;
}
function field(name,title,options,type='text'){let label=document.createElement('label');label.textContent=title;let elem=document.createElement(options?'select':'input');elem.name=name;elem.required=true;if(options)for(let [id,value] of Object.entries(options))elem.add(new Option(value.name,id));else elem.type=type;label.append(elem);el('slots').append(label)}
const picked=()=>Array.from(el('choices').querySelectorAll('input:checked'));
function matchingRules(type,count){
    const keys=[];
    if(count>1)keys.push('shared-scene');
    else if(type==='promotion')keys.push('05-poster-banner');
    return keys.filter(k=>mode.ecom_rules?.[k]);
}
const ruleNames={'05-poster-banner':'促销文字层级','shared-scene':'多商品场景合影','14-multi-product':'旧版多品规则'};
function showSkillChoice(){
    el('skillChoice').hidden=false;
    el('skillLabel').textContent='图集视觉 Skill';
    el('ruleHint').textContent=el('useSkills').checked?'封面突出活动主题，详情按商品分组。':'自由设计，不加载附加视觉规则。';
}
el('useSkills').checked=true;
el('output').onchange=preview;
function part(tag,text){
    const node=document.createElement(tag);
    node.textContent=text;
    return node;
}
function photo(product){
    const image=document.createElement('img');
    image.decoding='async';
    image.referrerPolicy='no-referrer';
    image.src=product.image;
    image.alt=product.name;
    image.onerror=()=>{image.hidden=true};
    return image;
}
function preview(){
    showSkillChoice();
    const chosen=picked(), max=mode.max_products||1;
    const files=el('upload').files;
    const promo=el('type').value==='promotion';
    el('basket').replaceChildren();
    el('counter').textContent=chosen.length+'/'+max;
    el('all').hidden=max===1||!el('choices').childElementCount;
    for(const box of el('choices').querySelectorAll('input')){
        box.disabled=max>1&&!box.checked&&(chosen.length>=max||chosen.some(x=>x.dataset.pid===box.dataset.pid));
    }
    const canAdd=el('choices').querySelector('input:not(:checked):enabled');
    el('all').textContent=canAdd?(el('choices').childElementCount>max?'选前 '+max+' 款':'全选'):'清空';
    el('checkList').hidden=!chosen.length;
    const cover=el('output').value==='cover';
    el('replace').hidden=mode.image!=='live';
    el('upload').required=mode.image==='live'&&mode.catalog!=='mysql'&&!showcase&&!cover;
    el('uploadText').textContent=files.length?'已替换 '+files.length+' 张':el('upload').required?'上传商品图（必填）':'替换商品图';
    el('generateText').textContent=cover?'生成封面':'生成图集';
    el('layoutHint').textContent='封面按创意选用商品图。'+(cover?'本次不生成商品详情。':'详情页按选品顺序自动分页。');
    const detailCount=chosen.length>1?'1–'+chosen.length:'1';
    el('cost').textContent=!chosen.length?'请先选择商品':mode.image==='live'?
        (cover?'1 张封面':'1 张封面 + '+detailCount+' 张详情页')+' · 按量计费':'仅生成方案与提示词。';
    chosen.forEach((box,i)=>{
        const p=catalog.products[box.dataset.pid], campaign=promo?catalog.campaigns[box.value]:null;
        const card=document.createElement('article');
        if(p.image)card.append(photo(p));
        card.append(part('small','图 '+(i+1)+' · #'+box.dataset.pid),part('b',p.name));
        if(campaign||p.price)card.append(part('strong',campaign?'活动价 ¥'+campaign.price:'¥'+p.price));
        card.append(part('small',p.detail||p.specs?.join(' · ')||''));
        if(campaign)card.append(part('small',campaign.period));
        if(files[i])card.append(part('small','替换图：'+files[i].name));
        el('basket').append(card);
    });
    updateForm();
}
function formSlots(append=false){
    if(append!==true)append=false;
    if(!append){
    el('slots').replaceChildren();
    el('upload').value='';
    }
    const last=new Set(picked().map(b=>b.dataset.pid));
    el('choices').replaceChildren();
    const t=el('type').value;
    const promo=t==='promotion';
    for(const [id,row] of Object.entries(promo?catalog.campaigns:catalog.products)){
        const pid=promo?row.product_id:id,p=catalog.products[pid];
        const label=document.createElement('label'), box=document.createElement('input');
        label.className='pick';
        box.type=mode.max_products?'checkbox':'radio';
        box.value=id;
        box.dataset.pid=pid;
        box.checked=last.delete(pid);
        box.setAttribute('aria-label',p.name);label.append(box);
        if(p.image){
            const img=photo(p);
            if(el('choices').childElementCount>=6)img.loading='lazy';
            label.append(img);
        }
        const caption=part('span',p.name);
        const detail=part('small','');
        if(row.price)detail.append(part('strong','¥'+row.price+' '));
        if(showcase&&!p.image)detail.append('需要上传主图');
        if(promo&&p.price)detail.append(part('s','¥'+p.price));
        label.title=p.name+(promo?' · '+row.period:'');
        caption.append(detail);
        label.append(caption);
        el('choices').append(label);
    }
    if(!picked().length&&el('choices').firstChild)el('choices').querySelector('input').checked=true;
    if(append){preview();return}
    if(t==='launch')field('launch_date','上市日期',null,'date');
    if(t==='brand')field('brand_theme','品牌主题');
    if(t==='holiday')field('holiday','节日名称');
    preview();
}
function restoreBrief(v){
    const b=v.spec.brief, promo=b.poster_type==='promotion';
    const ids=new Set((promo?(b.campaign_ids||[b.campaign_id]):(b.product_ids||[b.product_id])).map(String));
    const options=promo?catalog.campaigns:catalog.products;
    if(!Array.from(ids).every(id=>Object.hasOwn(options,id)))return;
    el('type').value=b.poster_type;
    formSlots();
    for(const box of el('choices').querySelectorAll('input'))box.checked=ids.has(box.value);
    for(const input of el('slots').querySelectorAll('input'))input.value=b[input.name]||'';
    el('preference').value=v.trace[0].preference||'';
    if(v.spec.page_kind){
        el('output').value=v.details.length?'album':'cover';
        el('useSkills').checked=!!v.trace[0].ecom_rules?.cover;
        selectIP(v.spec.ip_id);
    }
    preview();
}
function projectKey(){
    if(douyin)return 'poster-project:douyin:'+profile;
    return !catalog.shop_id||catalog.shop_id==='digital'?'poster-project':'poster-project:'+catalog.shop_id;
}
const roleNames={product:'商品分析',market:'市场分析',copy:'文案设计',visual:'视觉设计'};
function artPanel(v){
    const review=v.trace.findLast(e=>e.parent==='art_review'&&e.output.passed);
    const options=v.trace.findLast(e=>e.agent==='visual'&&e.output?.concepts)?.output.concepts;
    el('art').hidden=!review||!options;
    el('concepts').replaceChildren();
    if(el('art').hidden)return;
    const {selected_concept,reason}=review.output;
    el('decision').textContent='第 '+review.attempt+' 轮选中方案 '+selected_concept+'。'+reason;
    options.forEach(({theme,creative_idea,design},i)=>{
        const card=part('details',''),chosen=i+1===selected_concept;
        card.open=chosen;
        card.classList.toggle('chosen',chosen);
        card.append(part('summary',(chosen?'已选 · ':'')+'方案 '+(i+1)+'　'+theme),
            part('p',creative_idea),part('p',design.composition),part('small',design.palette+' · '+design.lighting));
        if(design.detail_layout)card.append(part('small','详情 · '+design.detail_layout+' · 每页最多 '+design.products_per_page+' 款'),
            part('small','封面 · '+design.product_refs.length+' 张商品图，'+design.ip_refs.length+' 张 IP 图 '+design.ip_role));
        el('concepts').append(card);
    });
}
function showPolicy(trace){
    const policy=trace[0]?.strategy, label=el('policyVersions');
    const activity={'promotion.cover':'促销','holiday.cover':'节日','launch.cover':'新品',
        'brand.cover':'品牌','recommendation.cover':'橱窗推荐'};
    label.hidden=!policy;
    label.textContent=policy?'本页策略 · '+(activity[policy.scene]||policy.scene)+' v'+policy.version+
        (policy.common_version?' · 通用规则 v'+policy.common_version:''):'';
}
function stepLabel(e){
    if(e.parent==='planning')return (e.default?'默认计划':'父 Agent 分发')+' · '+(e.run_market?'参考同类月榜':'使用指定卖点，跳过市场分析');
    if(e.parent==='references')return '选图 · IP '+e.ip.length+' 张，商品 '+e.products.length+' 张';
    if(e.parent==='detail')return '详情页 · 第 '+e.page+' 张';
    if(e.parent==='reference_retry')return '商品或参考图校验未通过，重新执行对应子任务';
    if(e.parent==='first'&&e.comparison_of)return '复用原图与文案 · 对照组';
    if(e.parent==='first')return '准备首轮商品资料';
    if(e.parent==='art_review'){
        const v=e.output;
        return '艺术总监 · 第 '+e.attempt+' 轮 · '+(v.passed?'选中方案 '+v.selected_concept:
            v.issues.map(i=>'退回'+roleNames[i.agent]+'，'+i.suggestion).join('。'));
    }
    if(e.stage)return (e.stage==='analysis'?'分析阶段':'设计阶段')+' · '+roleNames[e.agent]+
        (e.attempt>1?'（返工）':'')+(e.output.concepts?' · 3 套方案':'');
    if(e.mode==='patch'){
        const role=e.agent==='copy'?'文案':'视觉';
        const keys=Object.keys(e.output).filter(k=>k!=='products');
        for(const [id,delta] of Object.entries(e.output.products||{})){
            const item=[current.spec.facts].flat().find(p=>p.product_id===id);
            keys.push((item?.name||'#'+id)+' '+Object.keys(delta).map(k=>({position:'位置',size:'大小',selling_point:'卖点'})[k]||k).join('、'));
        }
        const fields=keys.join('、')||'无改动';
        return role+'增量 · 第 '+e.attempt+' 轮 · '+fields;
    }
    if(e.parent==='patch_review'){
        const review=e.output;
        const reasons=review.issues.map(i=>i.agent+'.'+i.field+'（'+i.reason+'）').join('，');
        return '父 Agent 审核 · '+(review.passed?'通过':'退回 '+reasons);
    }
    if(e.parent==='merge')return e.render_only?'沿用原设计稿，仅修改画面':'合并已审核的字段';
    if(e.parent==='revision')return e.source==='reflection'?'质检回改':'用户修图';
    return e.parent?'父 Agent · '+e.parent:e.agent?'子 Agent · '+e.agent:e.tool?'Tool · '+e.tool:'质检 · '+e.quality.status;
}
function comparePanel(v,other){
    if(v.spec.page_kind){el('pair').hidden=true;return}
    const rules=matchingRules(v.spec.brief.poster_type,Array.isArray(v.spec.facts)?v.spec.facts.length:1);
    const enabled=Object.keys(v.trace[0].ecom_rules||{}).length>0;
    el('pair').hidden=v.version!==1||!rules.length;
    el('pairGrid').replaceChildren();
    if(el('pair').hidden)return;
    for(const on of [false,true]){
        const card=part('article',''), item=on===enabled?v:other;
        const names=item?Object.keys(item.trace[0].ecom_rules||{}):rules;
        card.append(part('b',on?'B · '+names.map(k=>ruleNames[k]||k).join('、'):'A · 不加 Skill'));
        if(item){
            card.append(part('small','视觉方案 · '+(item.trace[0].text_model||'历史版本，模型未记录')));
            if(item.image.startsWith('/')){
                const link=part('a',''), img=document.createElement('img');
                link.href=item.image;link.target='_blank';link.rel='noopener';
                img.src=item.image;img.alt=on?'使用 Ecom 规则的成图':'原版成图';
                link.append(img);card.append(link);
            }
            card.append(part('small',item.spec.visual.composition));
            if(item.id===v.id)card.append(part('small','当前项目'));
            else{
                const link=part('a','打开此项目');
                link.href='?shop='+encodeURIComponent(item.spec.brief.shop_id)+'#project='+item.id;
                link.target='_blank';link.rel='noopener';
                card.append(link);
            }
        }else{
            if((v.trace[0].text_model||'local')!==(mode.text_model||'local')){
                card.append(part('small','当前文本模型与历史版本可能不同。要单独比较规则效果，请先运行新首轮。'));
            }
            if(on)for(const k of rules){
                const details=part('details','');
                details.append(part('summary','查看 Skill'),part('small',mode.ecom_rules[k]));
                card.append(details);
            }
            else card.append(part('small','使用原流程，不加入 Ecom 构图规则。'));
            const run=part('button',on?'生成 B 版':'生成 A 版');
            run.type='button';
            run.onclick=()=>action(async()=>{
                const next=await api('/projects/'+v.id+'/compare',{});
                localStorage.setItem(projectKey(),next.id);
                maxVersion=1;
                present(next,v);
                el('pair').scrollIntoView({block:'start'});
            },true);
            card.append(run);
            card.append(part('small',mode.image==='live'?'将调用付费生图服务，另存为新项目。':'仅记录图像提示词，不生成实图。'));
        }
        el('pairGrid').append(card);
    }
    if(v.trace[0].comparison_of&&!other){
        const source=v.trace[0].comparison_of;
        el('pairGrid').replaceChildren(part('small','正在读取原版…'));
        api('/projects/'+source+'/versions/1').then(base=>{
            if(current===v)comparePanel(v,base);
        }).catch(()=>{if(current===v)el('pairGrid').replaceChildren(part('small','原版暂时无法读取。'))});
    }
}
function present(v,other=null){
    current=v;
    comparePanel(v,other);
    artPanel(v);
    el('run').hidden=false;
    el('change').hidden=v.version!==maxVersion;
    el('version').replaceChildren();
    for(let i=1;i<=maxVersion;i++)el('version').add(new Option('版本 '+i,i,false,i===v.version));
    showPolicy(v.trace);
    el('steps').replaceChildren();
    for(const e of v.trace){
        const li=document.createElement('li');
        li.textContent=stepLabel(e);
        el('steps').append(li);
    }
    el('spec').textContent=JSON.stringify(v.spec,null,2);
    el('trace').textContent=JSON.stringify(v.trace,null,2);
    el('review').textContent='质检：'+v.review.status+'　'+v.review.feedback;
    el('image').hidden=!v.image.startsWith('/');
    if(!el('image').hidden)el('image').src=v.image;
    el('album').hidden=!v.spec.page_kind;
    el('editHint').textContent=mode.image==='live'?'修改会调用生图服务，按量计费。':'';
    if(v.spec.page_kind){
        el('image').hidden=true;
        const picker=el('pagePicker');
        picker.replaceChildren(new Option('第 1 张 · 封面',1));
        v.details.forEach((p,i)=>picker.add(new Option('第 '+(i+2)+' 张 · 详情',i+2)));
        showPage();
    }
    drawResult(v);
    remember(v);
    el('status').textContent='';
}
const backgroundButtons=document.querySelectorAll('[data-background]');
let tracking=null, clock=null;
function progress(stage, hint){
    el('working').hidden=false;
    el('submitControls').hidden=true;
    el('taskProgress').hidden=false;
    el('taskStage').textContent=el('working').querySelector('strong').textContent=stage;
    el('working').querySelector('small').textContent=hint;
    if(clock===null){
        const start=Date.now();
        const tick=()=>{
            const seconds=Math.floor((Date.now()-start)/1000);
            el('taskTime').textContent=el('elapsed').textContent='已等待 '+seconds+' 秒';
        };
        tick();
        clock=setInterval(tick,1000);
    }
}
function background(){
    // Stop only this browser's read requests. The server owns the accepted task.
    tracking?.abort();
}
backgroundButtons.forEach(button=>button.onclick=background);
async function action(fn,render=false){
    if(busy)return;
    busy=true;
    el('status').textContent=mode?'':'正在读取商品…';
    el('brief').querySelector('.fields').inert=true;
    el('submitControls').inert=true;
    el('tabs').inert=true;
    el('actions').inert=true;
    el('shop').disabled=el('version').disabled=true;
    if(render){
        switchPane('canvas');
        progress('正在提交','正在等待任务受理，请勿重复提交。');
    }
    try{await fn()}
    catch(e){
        if(tracking?.signal.aborted){
            const tip='已转到后台，可在「我的作品」查看进度。';
            el('status').textContent=tip;
            setTimeout(()=>{if(el('status').textContent===tip)el('status').textContent=''},4000);
            switchPane('setup');
        }else el('status').textContent=e.message;
    }
    finally{
        clearInterval(clock);
        clock=tracking=null;
        backgroundButtons.forEach(button=>button.hidden=true);
        busy=false;
        el('working').hidden=el('taskProgress').hidden=true;
        el('submitControls').hidden=el('submitControls').inert=false;
        el('brief').querySelector('.fields').inert=el('tabs').inert=el('actions').inert=false;
        el('shop').disabled=el('version').disabled=false;
    }
}
function dataUrl(file){return new Promise((resolve,reject)=>{let reader=new FileReader();reader.onload=()=>resolve(reader.result);reader.onerror=reject;reader.readAsDataURL(file)})}
function showPage(){
    const n=Number(el('pagePicker').value), p=n===1?current:current.details[n-2];
    const live=p.image.startsWith('/');
    el('pageImg').hidden=el('download').hidden=!live;
    if(live){
        el('pageImg').src=p.image;
        el('download').href=p.image;
        el('download').download='poster-v'+current.version+'-'+n+'.png';
    }
    el('albumReview').textContent=p.review.status+' · '+p.review.feedback;
    el('albumInfo').textContent=n===1?p.spec.copy.headline:p.spec.facts.map(x=>x.name).join(' · ');
    el('editHint').textContent='默认只改第 '+n+' 张。也可以在意见中分别注明页码。'+(mode.image==='live'?'修改按量计费。':'');
    showPolicy(p.trace);
    el('steps').replaceChildren(...p.trace.map(e=>part('li',stepLabel(e))));
    el('spec').textContent=JSON.stringify(p.spec,null,2);
    el('trace').textContent=JSON.stringify(p.trace,null,2);
    el('review').textContent='';
}
el('pagePicker').onchange=showPage;
let ips=[],editingIP=null,ipPhotos=[],mainPhoto=null;
function selectIP(id){
    editingIP=ips.find(x=>x.id===id)||null;
    el('ipChoice').value=editingIP?.id||'';
    el('ipName').value=editingIP?.name||'';
    el('ipIntro').value=editingIP?.description||'';
    el('ipKind').value=editingIP?.kind||'人物';
    el('ipDelete').hidden=!editingIP;
    el('ipFiles').value='';
    el('ipSummary').textContent=editingIP?editingIP.kind+' · '+editingIP.photos.length+' 张照片 · 仅用于封面':'';
    el('ipError').textContent='';
    ipPhotos=(editingIP?.photos||[]).map(p=>({...p,src:'/ips/'+id+'/photos/'+p.id}));
    mainPhoto=ipPhotos.find(p=>p.id===editingIP.main_id);
    drawPhotos();
}
function needsCheck(item){
    return !item.id || !editingIP?.verified || editingIP.kind!==el('ipKind').value;
}
function drawPhotos(){
    mainPhoto=ipPhotos.includes(mainPhoto)?mainPhoto:ipPhotos[0];
    el('photos').replaceChildren();
    ipPhotos.forEach((item,i)=>{
        const row=part('article',''), img=photo({name:'参考图 '+(i+1),image:item.src});
        const check=part('input',''),label=part('label','');
        check.type='radio';check.checked=item===mainPhoto;
        check.onchange=()=>{mainPhoto=item;drawPhotos()};
        label.append(check,' 主参考图');
        const remove=part('button','移除');remove.type='button';remove.className='secondary';
        remove.onclick=()=>{ipPhotos.splice(i,1);drawPhotos()};
        row.append(img,label,part('small','第 '+(i+1)+' 张 · '+(needsCheck(item)?'保存前校验':'校验通过')));
        if(item.id){
            const note=part('input','');note.type='text';note.maxLength=240;note.placeholder='照片备注（可选）';
            note.value=item.note;note.oninput=()=>item.note=note.value;row.append(note);
        }
        row.append(remove);el('photos').append(row);
    });
}
async function refreshIP(id){
    ips=await api('/ips');
    el('ipChoice').replaceChildren(new Option('不使用个人 IP',''),...ips.map(x=>new Option(x.name,x.id)));
    selectIP(id);
}
el('ipChoice').onchange=e=>selectIP(e.target.value);
el('ipKind').onchange=drawPhotos;
el('ipNew').onclick=()=>selectIP(null);
el('ipFiles').onchange=async e=>{
    const files=[...e.target.files];e.target.value='';
    if(ipPhotos.length+files.length>12||files.some(f=>f.size>8500000)){
        el('ipError').textContent='最多 12 张，单张请小于 8.5 MB';return;
    }
    ipPhotos.push(...await Promise.all(files.map(async f=>({src:await dataUrl(f)}))));
    drawPhotos();
};
async function changeIP(remove){
    if(remove&&!confirm('删除此 IP 和库中原图？已生成的图集仍会保留。'))return;
    const id=editingIP?.id;
    const data={name:el('ipName').value.trim(),kind:el('ipKind').value,description:el('ipIntro').value.trim(),
        revision:editingIP?.revision||0,keep:ipPhotos.filter(x=>x.id).map(x=>x.id),
        uploads:ipPhotos.filter(x=>!x.id).map(x=>x.src),main:ipPhotos.indexOf(mainPhoto),
        notes:Object.fromEntries(ipPhotos.filter(x=>x.id).map(x=>[x.id,x.note]))};
    if(!remove&&(!data.name||!data.description||!ipPhotos.length)){
        el('ipError').textContent='请填写名称、介绍并添加照片';return;
    }
    const count=ipPhotos.filter(needsCheck).length;
    if(!remove&&count&&!mode.ip_vision){
        el('ipError').textContent='DeepSeek 图片校验未启用，未保存';return;
    }
    el('ipError').textContent=remove?'正在删除…':count?'DeepSeek 正在校验 '+count+' 张照片…':'正在保存…';
    const controls=el('library').querySelectorAll('input,select,textarea,button:not(.close)');
    controls.forEach(node=>node.disabled=true);
    try{
        const res=await fetch('/ips'+(id?'/'+id:''),{method:remove?'DELETE':id?'PUT':'POST',
            headers:{'Content-Type':'application/json'},body:remove?undefined:JSON.stringify(data)});
        const result=await res.json();
        if(!res.ok)throw Error(typeof result.detail==='string'?result.detail:'保存失败，请核对 IP 信息');
        await refreshIP(result.id);
        el('library').dataset.previous=el('ipChoice').value;
        el('ipError').textContent=remove?'IP 已删除':'已保存并选用';
    }catch(e){
        if(!el('library').open)throw e;
        el('ipError').textContent=e.message;
    }
    finally{controls.forEach(node=>node.disabled=false)}
}
el('ipSave').onclick=()=>action(()=>changeIP(false));
el('ipDelete').onclick=()=>action(()=>changeIP(true));
el('type').onchange=()=>formSlots();
el('more').onclick=()=>action(async()=>{
    const batch=await api('/douyin/products?page='+(page+1));
    page++;
    Object.assign(catalog.products,batch.products);
    el('more').hidden=!batch.more;
    const top=el('choices').scrollTop;
    formSlots(true);
    el('choices').scrollTop=top;
    el('status').textContent='已加载 '+Object.keys(catalog.products).length+' 款商品。';
});
el('useSkills').onchange=showSkillChoice;
el('upload').onchange=preview;
el('choices').onchange=e=>{
    if(!mode.max_products)for(const b of picked())b.checked=b===e.target;
    el('upload').value='';
    preview();
};
el('all').onclick=()=>{
    const select=el('all').textContent!=='清空', ids=new Set();
    for(const b of el('choices').querySelectorAll('input')){
        b.checked=select&&ids.size<mode.max_products&&!ids.has(b.dataset.pid);
        if(b.checked)ids.add(b.dataset.pid);
    }
    el('upload').value='';
    preview();
};
function showShops(shops){
    const select=el('shop'),links=el('mallLinks');
    select.replaceChildren();
    links.replaceChildren();
    if(showcase)select.add(new Option(sample?'示例橱窗':'抖音橱窗',requested,true,true));
    for(const [id,name] of Object.entries(shops)){
        select.add(new Option(name,id,false,id===requested));
        const link=part('a',name);
        link.href='?shop='+encodeURIComponent(id);
        links.append(link);
    }
    el('mallEntry').hidden=!links.childElementCount;
    el('shopLabel').hidden=select.length<2;
    el('showcaseLabel').hidden=!showcase||!el('shopLabel').hidden;
}
async function refreshShops(){
    if(mode?.catalog!=='mysql')return;
    try{
        const {shops}=await api('/catalog');
        showShops(shops);
    }catch{
        // An unavailable local mall must not block the Douyin workspace.
    }
}
window.addEventListener('focus',refreshShops);
el('shop').onchange=()=>location.assign('?shop='+encodeURIComponent(el('shop').value));
const inProgress=t=>['PENDING','RUNNING'].includes(t.status);
const taskKey=()=>projectKey()+':task';
const listTasks=()=>api('/tasks?shop='+encodeURIComponent(catalog.shop_id||requested));
async function watchTask(task,restore=false){
    localStorage.setItem(taskKey(),task.id);
    switchPane('canvas');
    tracking=new AbortController();
    const {signal}=tracking;
    el('tabs').inert=el('shop').disabled=false;
    backgroundButtons.forEach(button=>button.hidden=false);
    const read=async path=>{
        try{return await api(path,undefined,undefined,AbortSignal.any([signal,AbortSignal.timeout(15000)]))}
        catch{throw Error('暂时无法读取进度。请到「我的作品」查看，暂勿重新生成。')}
    };
    while(inProgress(task)){
        progress(task.stage||'正在排队','已保存 '+task.completed+' 个步骤 · 可转到后台，稍后在「我的作品」查看。');
        await new Promise(resolve=>{
            const timer=setTimeout(done,1500);
            function done(){
                clearTimeout(timer);
                signal.removeEventListener('abort',done);
                resolve();
            }
            signal.addEventListener('abort',done,{once:true});
        });
        signal.throwIfAborted();
        task=await read('/tasks/'+task.id);
    }
    if(task.status!=='SUCCEEDED'){
        throw Error((task.error||'任务已暂停。')+' 请到「我的作品」查看任务。');
    }
    progress('正在加载作品','生成已完成，无需重复提交。');
    const path='/projects/'+task.project_id;
    const latest=await read(path);
    const v=task.result_version===latest.version?latest:await read(path+'/versions/'+task.result_version);
    maxVersion=latest.version;
    if(restore)restoreBrief(v.version===1?v:await read(path+'/versions/1'));
    localStorage.setItem(projectKey(),v.id);
    present(v);
    if(localStorage.getItem(taskKey())===task.id)localStorage.removeItem(taskKey());
}
async function submitTask(path,body){
    const key=crypto.randomUUID();
    const send=async()=>{
        try{return await api(path,body,key,AbortSignal.timeout(45000))}
        catch(e){
            if(e.name==='TimeoutError')throw Error('提交结果未确认，请先到「我的作品」检查任务，暂勿重新生成。');
            throw e;
        }
    };
    let task;
    try{task=await send()}
    catch(e){
        if(!(e instanceof TypeError))throw e;
        // The response could have been lost after the server committed the task.
        task=await send();
    }
    await watchTask(task);
}
el('brief').onsubmit=e=>{
    e.preventDefault();
    const force=e.submitter?.id==='regenerate';
    if(force&&!confirm('将使用当前设置重新生成并另存为新作品。'+(mode.image==='live'||mode.agent==='model'?'模型调用将重新计费。':'')+'继续吗？'))return;
    action(async()=>{
        const brief=Object.fromEntries(new FormData(e.target));
        brief.poster_type=el('type').value;
        const ids=picked().map(box=>box.value);
        if(!ids.length)throw Error('请至少选择一款商品');
        const key=brief.poster_type==='promotion'?'campaign_id':'product_id';
        if(ids.length===1)brief[key]=ids[0];else brief[key+'s']=ids;
        if(catalog.shop_id)brief.shop_id=catalog.shop_id;
        const body={brief,preference:el('preference').value,output:el('output').value,ip_id:el('ipChoice').value||null};
        if(mode.ecom_rules)body.use_ecom_skills=el('useSkills').checked;
        const files=Array.from(el('upload').files);
        if(e.submitter?.id==='queueSubmit'){
            if(files.length||body.ip_id)
                throw Error('商城队列仅支持原图封面。使用个人 IP 或替换图请点击下方生成按钮。');
            return mallTasks.submit({...body,output:'cover'},force);
        }
        if(el('upload').required&&!files.length){openDialog('files');throw Error('请先上传商品图')}
        if(files.length){
            if(files.length!==ids.length)throw Error('替换图数量应与所选商品一致，每款一张');
            if(files.some(f=>f.size>8500000))throw Error('每张商品原图请小于 8.5 MB');
            if(files.length===1)body.product_image=await dataUrl(files[0]);
            else body.product_images=await Promise.all(files.map(dataUrl));
        }
        await submitTask(force?'/tasks?force=true':'/tasks',body);
        if(!el('pair').hidden && location.hash!=='#developer')openDialog('logs');
    },true)
};
el('edit').onsubmit=e=>{e.preventDefault();action(async()=>{
    el('editPanel').close();
    const page=current.spec.page_kind?Number(el('pagePicker').value):null;
    await submitTask('/projects/'+current.id+'/tasks',{base_version:current.version,source:el('source').value,feedback:el('feedback').value,page});
    el('feedback').value='';
    if(page)goTo(page-1);
},true)};
el('version').onchange=()=>action(async()=>{
    try{present(await api('/projects/'+current.id+'/versions/'+el('version').value))}
    finally{el('version').value=String(current.version)}
});
// All controls use the underlying form fields, including restored projects.
const paths={
    metrics:'M3 3v18h18M8 16v-4m5 4V5m5 11V9',
    grid:'M3 3h7v7H3z M14 3h7v7h-7z M3 14h7v7H3z M14 14h7v7h-7z',
    folder:'M2 7V5a1 1 0 0 1 1-1h6l3 3h8a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2z',
    user:'M16 8a4 4 0 1 1-8 0 4 4 0 0 1 8 0M4 21v-2c0-6 16-6 16 0v2',
    help:'M22 12a10 10 0 1 1-20 0 10 10 0 0 1 20 0M9 9a3 3 0 1 1 5 2.2Q12 12.5 12 14M12 17h.01',
    settings:'M4 4v6m0 4v6M12 4v10m0 4v2M20 4v2m0 4v10M2 10h4v4H2zM10 14h4v4h-4zM18 6h4v4h-4z',
    shop:'M4 13v8h16v-8M2 9l2-6h16l2 6q-1 5-5 2-3 3-5 0-3 3-5 0-4 3-5-2M10 21v-6h4v6',
    reset:'M4 4v6h6M4 10a8.5 8.5 0 1 1 1 7',
    promotion:'M3 3h9l10 10-9 9L3 12zM8 8h.1',
    launch:'M3 15l3-5h3M9 21l5-3v-3M7 13Q10 3 21 3Q21 14 11 17zM6 17l-3 4M15 9h.01',
    brand:'M5 4v17M5 5q4-3 8-1t7 0v10q-3 2-7 0t-8 1',
    holiday:'M4 12v9h16v-9M2 7h20v5H2zM12 7v14M12 7Q5 8 6 4T12 7Q19 8 18 4T12 7',
    recommendation:'M12 21Q-3 11 4 5q4-3 8 1 4-4 8-1 7 6-8 16Z',
    album:'M2 8l10-5 10 5-10 5zM2 12l10 5 10-5M2 16l10 5 10-5',
    cover:'M3 4h18v16H3zM3 17l6-6 5 5 3-3 4 4M15 9h.1',
    list:'M4 6h.1M4 12h.1M4 18h.1M9 6h12M9 12h12M9 18h12',
    upload:'M12 15V3M7 8l5-5 5 5M3 15v5h18v-5',
    spark:'M10 4Q11 12 19 13Q11 14 10 22Q9 14 1 13Q9 12 10 4M19 2v6M16 5h6',
    minus:'M5 12h14',plus:'M4 12h16M12 4v16',
    expand:'M3 9V3h6M15 3h6v6M21 15v6h-6M9 21H3v-6',
    arrow:'M9 5l7 7-7 7', close:'M5 5l14 14M5 19L19 5',
    pen:'M4 15L17 2l5 5L9 20l-6 1zM14 5l5 5',
    download:'M12 3v12M7 10l5 5 5-5M3 16v5h18v-5'
};
function icon(name){
    const node=part('i','');
    node.innerHTML='<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="'+paths[name]+'"/></svg>';
    return node;
}
document.querySelectorAll('[data-i]').forEach(i=>i.replaceWith(icon(i.dataset.i)));
el('home').href=location.pathname+location.search;
el('evalLink').hidden=!['localhost','127.0.0.1','[::1]'].includes(location.hostname);
function switchPane(pane){document.body.dataset.pane=pane}
switchPane('setup');
el('workspace').onclick=()=>switchPane('setup');
document.querySelectorAll('[data-pane]').forEach(b=>{if(b.tagName==='BUTTON')b.onclick=()=>switchPane(b.dataset.pane)});
function openDialog(id){
    if(id==='recent'||id==='library')background();
    if(id==='recent')drawHistory();
    if(id==='library'){
        selectIP(el('ipChoice').value);
        el('library').dataset.previous=el('ipChoice').value;
    }
    el(id).showModal();
}
document.querySelectorAll('[data-open]').forEach(b=>b.onclick=()=>openDialog(b.dataset.open));
document.querySelectorAll('dialog:not(#mallPanel)').forEach(d=>{
    const b=part('button','');
    b.className='close icon';b.ariaLabel='关闭';b.append(icon('close'));b.onclick=()=>d.close();
    d.prepend(b);
    d.querySelectorAll('[data-close]').forEach(n=>n.onclick=()=>d.close());
    d.addEventListener('click',e=>{
        const r=d.getBoundingClientRect();
        if(e.target===d&&(e.clientX<r.left||e.clientX>r.right||e.clientY<r.top||e.clientY>r.bottom))d.close();
    });
});
el('clearFiles').onclick=()=>{el('upload').value='';preview();el('files').close()};
el('library').onclose=()=>selectIP(el('library').dataset.previous);
el('preference').oninput=()=>el('count').textContent=el('preference').value.length+' / 1000';
function syncOptions(key){
    const select=el(key),wrap=el(key+'s');
    if(!wrap.children.length){
        for(const o of select.options){
            const b=part('button','');
            b.type='button';b.disabled=o.disabled;
            b.append(icon(o.value),o.text);
            b.onclick=()=>{select.value=o.value;select.dispatchEvent(new Event('change'))};
            wrap.append(b);
        }
    }
    [...wrap.children].forEach((b,i)=>b.setAttribute('aria-pressed',i===select.selectedIndex));
}
function updateForm(){
    syncOptions('type');syncOptions('output');el('preference').oninput();
    el('regenerate').disabled=el('generate').disabled=!picked().length;
    if(!current)drawSamples();
}
function newDraft(){
    if(busy)return;
    current=null;
    localStorage.removeItem(projectKey());
    localStorage.removeItem(taskKey());
    el('actions').hidden=el('version').hidden=el('pageImg').hidden=el('image').hidden=true;
    el('status').textContent='';
    el('preference').value=el('feedback').value='';
    el('output').value='album';
    el('type').selectedIndex=[...el('type').options].findIndex(o=>!o.disabled);
    el('useSkills').checked=true;
    el('choices').replaceChildren();
    selectIP(null);formSlots();switchPane('setup');setZoom(100);
    document.querySelector('.fields').scrollTop=0;
}
el('reset').onclick=newDraft;
el('newProject').onclick=()=>{el('recent').close();newDraft()};
function recentIds(){
    try{return JSON.parse(localStorage.getItem(projectKey()+':recent')||'[]').filter(id=>/^[a-f0-9]{32}$/.test(id))}
    catch{return []}
}
function remember(v){
    const ids=[v.id,...recentIds().filter(id=>id!==v.id)].slice(0,20);
    localStorage.setItem(projectKey()+':recent',JSON.stringify(ids));
}
async function drawHistory(){
    const ids=recentIds(), list=el('historyList');
    const tasks=el('taskList');
    tasks.replaceChildren();
    list.replaceChildren();
    const labels={PENDING:'排队中',RUNNING:'进行中',INTERRUPTED:'已中断',FAILED:'未完成',UNKNOWN:'生图结果待确认'};
    const records=await listTasks().catch(()=>{tasks.append(part('small','暂时无法读取任务。'));return []});
    for(const task of records){
        if(task.status==='SUCCEEDED'){
            if(!ids.includes(task.project_id))ids.push(task.project_id);
            continue;
        }
        const item=part('article',''), info=part('div', (task.kind==='edit'?'修改':'生成')+' · '+labels[task.status]);
        const time=new Date(task.updated_at.replace(' ','T')+'Z').toLocaleString();
        info.append(part('small',time+' · '+task.stage+' · 已保存 '+task.completed+' 步'));
        if(task.error)info.append(part('small',task.error));
        const button=part('button',inProgress(task)?'查看进度':task.status==='UNKNOWN'?'确认重试':'继续任务');
        button.onclick=()=>{
            const uncertain=task.status==='UNKNOWN';
            if(uncertain&&!confirm('上次生图结果未知，重新请求这一页可能重复计费。确认继续吗？'))return;
            el('recent').close();
            action(async()=>{
                const next=inProgress(task)?task:await api('/tasks/'+task.id+'/resume'+(uncertain?'?confirm=true':''),{});
                await watchTask(next,true);
            },true);
        };
        item.append(info,button);tasks.append(item);
    }
    if(!ids.length&&!tasks.childElementCount)list.append(part('p','还没有作品，生成后会自动保存在这里。'));
    for(const id of ids){
        const a=part('a','正在读取…');
        list.append(a);
        try{
            const v=await api('/projects/'+id);
            a.href='?shop='+encodeURIComponent(requested)+'#project='+id;
            a.onclick=e=>{e.preventDefault();el('recent').close();localStorage.setItem(projectKey(),id);location.assign(location.pathname+location.search+'#project='+id);location.reload()};
            a.replaceChildren();
            if(v.image.startsWith('/'))a.append(photo({image:v.image,name:'封面'}));
            a.append(part('b',v.spec.copy.headline),part('small','版本 '+v.version));
        }catch(e){
            if(e.status===404)a.remove();
            else a.textContent='作品暂时无法打开';
        }
    }
}
// Samples stay in the browser. No draft illustration or sample grouping is sent to the Agent.
let pageIndex=0,zoom=100;
function setZoom(n){
    zoom=Math.min(200,Math.max(50,n));
    el('scale').textContent=zoom+'%';
    el('paper').style.setProperty('--zoom',zoom/100);
    const sc=el('scroll');
    sc.scrollLeft=(sc.scrollWidth-sc.clientWidth)/2;
    sc.scrollTop=(sc.scrollHeight-sc.clientHeight)/2;
}
el('minus').onclick=()=>setZoom(zoom-10);
el('plus').onclick=()=>setZoom(zoom+10);
el('scale').onclick=()=>setZoom(100);
el('expand').onclick=()=>{document.body.classList.toggle('focus');setZoom(100)};
function highlight(index){
    pageIndex=index;
    const page=el('film').children[index];
    for(const b of el('film').children)b.setAttribute('aria-pressed',b===page);
    page?.scrollIntoView({block:'nearest',inline:'nearest'});
}
function goTo(i){
    const n=el('film').children.length;
    if(!n)return;
    const index=(i+n)%n;
    if(current&&current.spec.page_kind){
        el('pagePicker').value=index+1;showPage();
        const p=index?current.details[index-1]:current;
        showTrace(p);
    }else if(!current){
        el('draft').replaceChildren(el('film').children[index].firstElementChild.cloneNode(true));
    }
    highlight(index);setZoom(100);
}
el('prev').onclick=()=>goTo(pageIndex-1);
el('next').onclick=()=>goTo(pageIndex+1);
document.addEventListener('keydown',e=>{
    if(location.hash==='#developer'||document.querySelector('dialog[open]')||e.target.matches('input,select,textarea'))return;
    if(e.key==='Escape')document.body.classList.remove('focus');
    if(e.key==='ArrowLeft')el('prev').click();
    if(e.key==='ArrowRight')el('next').click();
});
function film(pages,index){
    const wrap=el('film');wrap.replaceChildren();
    el('prev').hidden=el('next').hidden=pages.length<2;
    pages.forEach((node,i)=>{
        const button=part('button','');
        button.append(node,part('span',i?'详情 '+i:'封面'));
        button.onclick=()=>goTo(i);
        wrap.append(button);
    });
    highlight(Math.min(index,pages.length-1));
}
function drawSamples(){
    const seafood=requested==='seafood',digital=requested==='digital',market=requested==='market';
    const theme=seafood?'sea':digital?'tech':'treat';
    const label=catalog.shops?.[catalog.shop_id]||el('showcaseLabel').textContent||'精选好物';
    const products=picked().map(box=>{
        const p=catalog.products[box.dataset.pid];
        return {...p,price:el('type').value==='promotion'?catalog.campaigns[box.value].price:p.price};
    });
    const cover=part('div','');cover.className='sample '+theme;
    const sub={promotion:'限时特惠',brand:'品牌精选',launch:'新品首发',holiday:'节日好礼',recommendation:'好物推荐'};
    const headline=seafood?'鲜从海来':digital?'焕新视界':market?'四季好味':'零食派对';
    cover.append(part('small',label),part('strong',headline),part('span',(seafood?'海味专场':digital?'数码精选':'美味集结')+'  ·  '+sub[el('type').value]));
    if(!seafood&&products[0]?.image)cover.append(photo(products[0]));
    if(market)cover.classList.add('seasonal');
    cover.append(part('footer',seafood?'SEAFOOD  MARKET':digital?'DIGITAL  EDITION':market?'FRESH  MARKET':'SNACK  CLUB'));
    const pages=[cover];
    if(el('output').value==='album'){
        for(let i=0;i<products.length;i+=4){
            const sheet=part('div','');sheet.className='sample sheet '+theme;
            sheet.append(part('small',label),part('b',sub[el('type').value]));
            const grid=part('div','');
            for(const p of products.slice(i,i+4)){
                const cell=part('article','');
                if(p.image)cell.append(photo(p));
                cell.append(part('b',p.name),part('em',p.price?'¥'+p.price:''));
                grid.append(cell);
            }
            sheet.append(grid,part('footer','—  0'+(i/4+1)+'  —'));pages.push(sheet);
        }
    }
    el('badge').textContent='排版示例';
    el('badge').title='仅示意图集结构，实际设计与分页以生成结果为准';
    el('draft').hidden=false;
    film(pages,pageIndex);
    goTo(pageIndex);
}
function showTrace(p){
    el('draft').hidden=p.image.startsWith('/');
    if(el('draft').hidden)return;
    const note=part('div','');note.className='note';
    note.append(icon('spark'),part('b',p.spec.copy?.headline||'商品详情'),part('span',mode.image==='live'?'这是之前保存的模拟设计稿，不含成图':'方案已生成，当前模式不出图'),part('small','点击创作记录查看设计稿与提示词'));
    el('draft').replaceChildren(note);
}
function drawResult(v){
    const pages=[v,...(v.details||[])];
    el('actions').hidden=el('version').hidden=false;
    el('badge').textContent=v.image.startsWith('/')?'已生成':'设计稿';
    el('badge').title='当前作品，重新生成将另存为新作品';
    if(!v.spec.page_kind){
        el('pageImg').hidden=true;
        el('download').hidden=!v.image.startsWith('/');
        el('download').href=v.image;el('download').download='poster-v'+v.version+'.png';
    }
    showTrace(v);
    film(pages.map((p,i)=>p.image.startsWith('/')?photo({name:i?'详情':'封面',image:p.image}):icon('cover')),0);
    setZoom(100);
}
action(async()=>{
    mode=await api('/mode');
    el('ipCheckHint').textContent='1–12 张，选一张清晰的主图。'+(mode.ip_vision?
        '点击保存会将新增、未校验或变更类型的照片缩略图发给 DeepSeek，按量计费。主体类型匹配且清晰可辨，全部通过后才保存。':
        'DeepSeek 校验未启用，暂时无法保存需要校验的照片。');
    if(!params.has('shop')&&!douyin&&!params.has('example')){
        const auth = await api('/douyin/status').catch(()=>null);
        if(auth?.connected){location.replace('?shop=douyin'+location.hash);return}
    }
    if(!params.has('shop')&&!douyin&&mode.catalog!=='mysql'){
        location.replace('?shop=digital'+location.hash);
        return;
    }
    el('mallPilot').hidden=!(!standalone&&requested==='market'&&mode.catalog==='mysql');
    const mall=!showcase&&mode.catalog==='mysql';
    const imageMode=mode.image==='trace'?'仅记录生图提示词':mode.image_model+'（按量计费）';
    const origin=sample?'示例橱窗':douyin?'抖音橱窗':mall?'商城 MySQL':'示例目录';
    el('mode').textContent=[origin,mode.agent==='local'?'本地文案':(mode.text_model||'模型')+'（按量计费）',
        imageMode,mode.vision_review?'自动视觉质检已开启':'自动视觉质检未开启'].join(' / ');
    if(douyin){
        refreshShops();
        const auth=await api('/douyin/status');
        const errors={cancel:'授权已取消，可重新发起。',scope:'应用或用户未授予橱窗读取权限。',failed:'授权失败，请检查应用配置后重试。'};
        if(!auth.connected||params.has('oauth')){
            el('right').hidden=true;
            el('connect').hidden=false;
            el('status').textContent='';
            el('authMessage').textContent=auth.problem||errors[params.get('oauth')]||'';
            el('authorize').hidden=!!auth.problem;
            el('setup').hidden=!auth.problem;
            if(auth.connected)el('authMessage').append(' ',Object.assign(part('a','返回已连接的橱窗'),{href:'/'}));
            const samples=await api('/douyin/products?sample=true');
            for(const p of Object.values(samples.products))el('sampleStrip').append(photo(p));
            return;
        }
        profile=auth.profile;
    }
    el('sourceNav').hidden=false;
    el('sourceName').textContent=sample?'示例橱窗 · 本地样例，未读取抖音数据':douyin?'我的抖音橱窗 · 已连接':origin;
    el('backToDouyin').hidden=douyin;
    el('backToMall').hidden=!showcase;
    el('reauth').hidden=el('disconnect').hidden=!douyin;
    catalog=await api(showcase?'/douyin/products'+(sample?'?sample=true':''):'/catalog?shop_id='+encodeURIComponent(requested));
    await refreshIP();
    el('left').hidden=el('right').hidden=el('tabs').hidden=el('mobile').hidden=false;
    el('showcaseLabel').hidden=!showcase||!el('shopLabel').hidden;
    el('showcaseLabel').textContent=sample?'示例橱窗':'抖音橱窗';
    el('status').textContent='';
    if(showcase){
        el('requirements').textContent='橱窗选品';
        el('type').options[0].replaceWith(new Option('好物推荐','recommendation',true,true));
        el('more').hidden=!catalog.more;
        el('preference').placeholder='例如：适合日常分享，轻松活泼';
    }
    if(sample)refreshShops();
    if(!showcase)showShops(catalog.shops||{});
    if(catalog.shop_id==='snacks')el('preference').placeholder='例如：适合周末朋友聚会，轻松活泼';
    if(catalog.shop_id==='seafood')el('preference').placeholder='例如：主打便捷烹饪，标题押韵，海蓝色调';
    if(catalog.shop_id==='market')el('preference').placeholder='例如：周末早餐，主推草莓和酸奶，画面清新明亮';
    el('uploadLabel').hidden=mode.image!=='live';
    el('upload').required=mode.image==='live'&&!mall&&!showcase;
    if(showcase)el('uploadLabel').firstChild.textContent='商品原图（可选，默认使用橱窗主图）';
    if(mall) el('uploadLabel').firstChild.textContent='商品原图（可选，默认使用商城图片）';
    if(!showcase&&!Object.keys(catalog.campaigns).length){
        el('type').querySelector('[value="promotion"]').disabled=true;
        el('type').value='brand';
    }
    formSlots();
    if(!Object.keys(catalog.products).length)el('status').textContent='暂无可展示的商品，请检查店铺或加载下一页。';
    const example = params.get('example');
    if(example && requested==='market'){
        const samples = await api('/dev/eval/examples');
        const sample = samples.find(x=>x.id===example);
        if(!sample)throw Error('未找到该测试题');
        const b=sample.request.brief;
        const ids=(b.campaign_ids||b.product_ids||[b.campaign_id||b.product_id]).map(String);
        const available = b.poster_type==='promotion'?catalog.campaigns:catalog.products;
        if(!ids.every(id=>Object.hasOwn(available,id)))throw Error('部分商品或活动已下架，请重新选择。');
        el('output').value='cover';
        restoreBrief({spec:{brief:b},trace:[{preference:sample.question}]});
        history.replaceState(null,'','?shop=market');
        return;
    }
    const linked=location.hash.match(/^#project=([a-f0-9]{32})$/);
    let interrupted;
    if(!linked){
        const records=await listTasks().catch(()=>[]);
        const saved=localStorage.getItem(taskKey());
        const task=records.find(t=>t.id===saved&&inProgress(t))||records.find(inProgress)||records.find(t=>t.id===saved);
        if(task&&(inProgress(task)||task.status==='SUCCEEDED'))return watchTask(task,true);
        interrupted=task;
    }
    let id=linked?linked[1]:localStorage.getItem(projectKey());
    if(id&&/^[a-f0-9]{32}$/.test(id)){
        try{
            const latest=await api('/projects/'+id);
            if(catalog.shop_id && latest.spec.brief.shop_id!==catalog.shop_id){
                if(linked)location.replace('?shop='+encodeURIComponent(latest.spec.brief.shop_id)+location.hash);
                return;
            }
            if(mode.image==='live' && latest.image.startsWith('mock://')){
                const first=latest.version===1?latest:await api('/projects/'+id+'/versions/1').catch(()=>null);
                if(first)restoreBrief(first);
                el('status').textContent='已启用真实生图，请核对选品和个人 IP 后点击生成，按量计费。';
            }else{
                maxVersion=latest.version;
                // Edit traces only contain changes. Recover the original form from the first run.
                const first=latest.version===1?latest:await api('/projects/'+id+'/versions/1').catch(()=>null);
                if(first)restoreBrief(first);
                present(latest);
                switchPane('canvas');
                if(linked){
                    localStorage.setItem(projectKey(),id);
                    history.replaceState(null,'',location.pathname+location.search);
                    if(!el('pair').hidden && location.hash!=='#developer')openDialog('logs');
                }
            }
        }catch(e){el('status').textContent=e.message}
    }
    if(interrupted)el('status').textContent='上次任务尚未完成，可在「我的作品」查看进度并继续。';
});
}
