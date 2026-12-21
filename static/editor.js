(()=>{
const f=document.querySelector('#photos');if(!f)return;
const p=document.querySelector('#photo-preview'),b=document.querySelector('textarea[name=body]');
const picker=document.createElement('input');picker.type='file';picker.accept=f.accept;picker.multiple=true;picker.hidden=true;f.after(picker);f.hidden=true;
let files=[],urls=[];const status=document.createElement('p');status.setAttribute('aria-live','polite');p.before(status);
function render(){const dt=new DataTransfer();files.forEach(x=>dt.items.add(x));f.files=dt.files;urls.forEach(URL.revokeObjectURL);urls=[];p.replaceChildren();status.textContent=`${files.length}/30장 · ${(files.reduce((a,x)=>a+x.size,0)/1048576).toFixed(2)}/30MB`;
files.forEach((file,i)=>{const box=document.createElement('div'),im=document.createElement('img'),btn=document.createElement('button');im.alt=file.name;im.src=URL.createObjectURL(file);urls.push(im.src);btn.type='button';btn.textContent='삭제';btn.onclick=()=>{files.splice(i,1);render()};box.append(im,btn);p.append(box)})}
document.querySelector('#photo-button').onclick=()=>picker.click();document.querySelector('label[for=photos]').onclick=e=>{e.preventDefault();picker.click()};
picker.onchange=()=>{const next=files.concat(Array.from(picker.files));picker.value='';if(next.length>30||next.reduce((a,x)=>a+x.size,0)>31457280){alert('최대 30장, 합계 30MB. 기존 첨부는 유지됩니다.');return}if(next.some(x=>!['image/jpeg','image/png'].includes(x.type))){alert('JPG 또는 PNG만 첨부 가능합니다.');return}files=next;render()};
document.querySelector('#link-button').onclick=()=>{const v=prompt('링크 주소 (https://)');if(v&&/^https?:\/\//i.test(v)){b.setRangeText(v,b.selectionStart,b.selectionEnd,'end');b.focus()}};render();
})();
