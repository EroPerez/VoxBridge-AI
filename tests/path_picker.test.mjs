import test from "node:test";
import assert from "node:assert/strict";
import {readFileSync} from "node:fs";
import {runInNewContext} from "node:vm";

function fixture(request) {
 const element = () => Object.assign(new EventTarget(), {
  before(row){ this.row=row; }, append(...children){this.children=children;},
  classList:{add(){},remove(){}}, setAttribute(){}, removeAttribute(){},getClientRects(){return [];}
 });
 const input=Object.assign(element(),{id:"sample",labels:[{textContent:"Audio"}],value:"before",dataset:{picker:"audio"}});
 const upload=Object.assign(element(),{dataset:{picker:"upload",trigger:"drop"}});
 const drop=element(),files=[];
 const document={querySelectorAll:()=>[input,upload],createElement:element,getElementById:()=>drop};
 const script=readFileSync(new URL("../voxbridge/ui/path-picker.js",import.meta.url),"utf8");
 const mount=runInNewContext(script+"\nattachPathPickers",{document,Event});
 const picker=mount({request,onAudio:file=>files.push(file),onError:error=>files.push(error)});
 return {input,picker,upload,drop,files};
}

test("cancel preserves manual input and selection announces the new path",async()=>{
 const responses=[null,"/tmp/Mi canción.wav"];
 const {input,picker}=fixture(async (route,data)=>{
  assert.equal(route,"pick-path");
  assert.equal(data.kind,"audio");
  return {path:responses.shift()};
 });
 let changes=0;
 input.addEventListener("change",()=>changes++);
 await picker.choose("sample");
 assert.equal(input.value,"before");
 assert.equal(changes,0);
 await input.row.children[1].onclick();
 assert.equal(input.value,"/tmp/Mi canción.wav");
 assert.equal(changes,1);
});

test("in-flight dialog does not overwrite new manual input or launch twice",async()=>{
 let finish, requests=0;
 const {input,picker}=fixture(()=>new Promise(resolve=>{requests++;finish=resolve;}));
 const pending=picker.choose("sample");
 await picker.choose("sample");
 input.value="edited";
 finish({path:"/other"});
 await pending;
 assert.equal(requests,1);
 assert.equal(input.value,"edited");
 assert.equal(input.row.children[1].disabled,false);
});

test("upload mode forwards a single File without requesting a path",()=>{
 const {upload,drop,files}=fixture(()=>assert.fail("Unexpected path request"));
 const file={name:"sample.wav"};
 upload.files=[file];
 upload.onchange();
 drop.ondrop({preventDefault(){},dataTransfer:{files:[file]}});
 assert.deepEqual(files,[file,file]);
});
