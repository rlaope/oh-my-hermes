"""Optional real-Chromium controls regressions; no installed browser library.

Run with OMH_TEST_CHROMIUM pointing to an existing Chromium executable.
OMH_TEST_SITE may point to a disposable Pages candidate, otherwise repo site/.
OMH_TEST_EVIDENCE optionally stores rects and screenshots outside the checkout.
Only loopback requests are allowed; this is UI evidence, not a network audit.
"""
import json
import os
from pathlib import Path
import shutil
import subprocess
import unittest

ROOT = Path(__file__).resolve().parents[1]
BROWSER_TEST = r"""
const {spawn} = require('node:child_process');
const fs = require('node:fs');
const path = require('node:path');
const http = require('node:http');
const chrome = spawn(process.env.OMH_TEST_CHROMIUM,
  ['--headless=new','--no-first-run','--no-default-browser-check','--no-proxy-server',
   '--disable-background-networking','--disable-gpu','--remote-debugging-pipe',
   '--user-data-dir='+process.env.OMH_TEST_PROFILE],
  {stdio:['ignore','ignore','pipe','pipe','pipe']});
chrome.stderr.on('data', data => process.stderr.write(data));
chrome.on('exit', code => {for (const p of pending.values()) p.reject(new Error('Chromium exited '+code));pending.clear();});
let serial=0, buffer='', pending=new Map(), events=[];
chrome.stdio[4].on('data', data => {
  buffer += data.toString();
  let end;
  while ((end=buffer.indexOf('\0'))>=0) {
    const msg=JSON.parse(buffer.slice(0,end)); buffer=buffer.slice(end+1);
    if (msg.id) {const p=pending.get(msg.id);pending.delete(msg.id);
      msg.error?p.reject(new Error(JSON.stringify(msg.error))):p.resolve(msg.result);}
    else events.push(msg);
  }
});
const send=(method,params={},sessionId)=>new Promise((resolve,reject)=>{
  const id=++serial;pending.set(id,{resolve,reject});
  if(process.env.OMH_TEST_DEBUG)process.stderr.write(method+'\n');
  setTimeout(()=>{if(pending.has(id)){pending.delete(id);reject(new Error('CDP timeout: '+method));}},10000).unref();
  chrome.stdio[3].write(JSON.stringify({id,method,params,sessionId})+'\0');
});
let session;
const cmd=(method,params={})=>send(method,params,session);
const evaluate=async expression=>{
  const r=await cmd('Runtime.evaluate',{expression,returnByValue:true,awaitPromise:true});
  if(r.exceptionDetails)throw new Error(JSON.stringify(r.exceptionDetails));
  return r.result.value;
};
const key=async k=>{await cmd('Input.dispatchKeyEvent',{type:'keyDown',key:k});
  await cmd('Input.dispatchKeyEvent',{type:'keyUp',key:k});};
const records=[], failures=[];
const check=(ok,message)=>{if(!ok)failures.push(message);};
const server=http.createServer((req,res)=>{
  if(process.env.OMH_TEST_DEBUG)process.stderr.write('HTTP '+req.url+'\n');
  const url=new URL(req.url,'http://localhost');
  let file=path.join(process.env.OMH_TEST_SITE,decodeURIComponent(url.pathname));
  if(file.endsWith('/'))file+='index.html';
  if(!file.startsWith(process.env.OMH_TEST_SITE+path.sep)){res.writeHead(403);res.end();return;}
  fs.readFile(file,(err,data)=>{if(err){res.writeHead(404);res.end();return;}
    const mime={'.js':'text/javascript','.css':'text/css','.html':'text/html','.png':'image/png','.svg':'image/svg+xml'};
    res.setHeader('Content-Type',mime[path.extname(file)]||'application/octet-stream');res.end(data);});
});
(async()=>{
  await new Promise(resolve=>server.listen(0,'127.0.0.1',resolve));
  const origin='http://127.0.0.1:'+server.address().port;
  const context=await send('Target.createBrowserContext');
  const target=await send('Target.createTarget',{url:'about:blank',browserContextId:context.browserContextId});
  session=(await send('Target.attachToTarget',{targetId:target.targetId,flatten:true})).sessionId;
  await cmd('Page.enable');await cmd('Runtime.enable');
  await cmd('Network.enable');
  // External HTTPS is deliberately blocked: this measures local UI, not network health.
  await cmd('Network.setBlockedURLs',{urls:['https://*']});
  const mode=process.env.OMH_TEST_MODE;
  const langs=['en','ko','ja','zh'];
  const widths=[320,390,1440];
  const pages=process.env.OMH_TEST_SMOKE?['/','/docs/memory/']:['/guide/'];
  for(const page of pages)for(const lang of langs)for(const width of widths){
    const enabled=mode!=='noscript';
    await cmd('Emulation.setScriptExecutionDisabled',{value:!enabled});
    await cmd('Emulation.setDeviceMetricsOverride',{width,height:844,deviceScaleFactor:1,mobile:false});
    const url=origin+(lang==='en'?'':'/'+lang)+page+(mode==='keyboard'?'?keep=1#controls':'');
    await cmd('Page.navigate',{url});
    for(let n=0;n<100;n++){
      await new Promise(r=>setTimeout(r,20));
      if(await evaluate("document.readyState==='complete' && !!document.querySelector('[data-locale-picker]')"))break;
    }
    const label=[mode,lang,page.replaceAll('/','-'),width].join('-');
    const measure=()=>evaluate(`(()=>{
      const root=document.querySelector('[data-locale-picker]'),button=root.querySelector('button');
      const rect=e=>{const r=e.getBoundingClientRect();return {left:r.left,right:r.right,top:r.top,bottom:r.bottom,width:r.width,height:r.height}};
      return {scrollY,viewport:innerWidth,overflow:document.documentElement.scrollWidth,
        root:rect(root),button:rect(button),links:[...root.querySelectorAll('a')].map(a=>({text:a.textContent,href:a.href,rect:rect(a)})),
        h1:rect(document.querySelector('h1')),header:rect(root.closest('header')||root.parentElement),
        active:{tag:document.activeElement.tagName,language:document.activeElement.getAttribute('hreflang')},menuHidden:root.querySelector('ul').hidden};})()`);
    let r=await measure();
    check(r.scrollY===0,label+' initial scrollY '+r.scrollY);
    check(r.overflow<=width,label+' document overflow '+r.overflow);
    check(r.links.length===4,label+' four links');
    if(mode==='keyboard'){
      await evaluate("document.querySelector('[data-locale-picker] button').focus()");
      await key('ArrowDown');
      const current=await evaluate("document.activeElement.getAttribute('hreflang')");
      check(current===(lang==='zh'?'zh-Hans':lang),label+' first ArrowDown focused '+current);
      await key('ArrowDown');
      const next=await evaluate("document.activeElement.getAttribute('hreflang')");
      check(next===['ko','ja','zh-Hans','en'][langs.indexOf(lang)],label+' next ArrowDown '+next);
      await key('Home');check(await evaluate("document.activeElement.hreflang==='en'"),label+' Home');
      await key('End');check(await evaluate("document.activeElement.hreflang==='zh-Hans'"),label+' End');
      await key('ArrowDown');check(await evaluate("document.activeElement.hreflang==='en'"),label+' wrap down');
      await key('ArrowUp');check(await evaluate("document.activeElement.hreflang==='zh-Hans'"),label+' wrap up');
      await key('Escape');check(await evaluate("document.activeElement.matches('[data-locale-picker] button') && document.querySelector('[data-locale-picker] ul').hidden"),label+' Escape');
      await key('ArrowUp');check(await evaluate("document.activeElement.hreflang==='zh-Hans'"),label+' button ArrowUp');
      await key('Escape');
      await evaluate("document.querySelector('[data-locale-picker] button').click()");
      check(!(await measure()).menuHidden,label+' click open');
      const openRect=await measure();
      r.open=openRect;
      r.layout=await evaluate(`(()=>{
        const root=document.querySelector('[data-locale-picker]');
        return [root,root.querySelector('ul'),root.closest('.nav'),root.closest('.top__in')].filter(Boolean).map(e=>{
          const b=e.getBoundingClientRect(),s=getComputedStyle(e);
          return {element:e.className,left:b.left,right:b.right,width:b.width,
            flexWrap:s.flexWrap,minWidth:s.minWidth,justifyContent:s.justifyContent,
            position:s.position,leftInset:s.left,rightInset:s.right};});})()`);
      if(process.env.OMH_TEST_EVIDENCE){
        const shot=await cmd('Page.captureScreenshot',{format:'png'});
        fs.writeFileSync(path.join(process.env.OMH_TEST_EVIDENCE,label+'-open.png'),Buffer.from(shot.data,'base64'));
      }
      check(openRect.links.every(a=>a.rect.left>=0&&a.rect.right<=width&&a.rect.top>=0),label+' open link geometry');
      check(openRect.overflow<=width,label+' open document overflow '+openRect.overflow);
      check(openRect.links.every(a=>a.href.endsWith('?keep=1#controls')),label+' query/hash');
      await evaluate("document.querySelector('h1').click()");check((await measure()).menuHidden,label+' outside click');
      await evaluate("document.querySelector('[data-locale-picker] button').click();document.querySelector('a').focus()");
      check((await measure()).menuHidden,label+' focusout');
    }else if(enabled){
      check(r.button.left>=0&&r.button.right<=width,label+' button rect '+JSON.stringify(r.button));
    }else{
      check(r.links.every(a=>a.rect.left>=0&&a.rect.right<=width&&a.rect.top>=0&&a.rect.bottom<=844),label+' no-JS link rects '+JSON.stringify(r.links));
      check(r.links.every(a=>a.rect.bottom<=r.h1.top),label+' links must not cover H1');
      const reached=[];
      for(let n=0;n<35&&reached.length<4;n++){
        await key('Tab');const v=await evaluate("document.activeElement.matches('[data-locale-picker] a')?document.activeElement.hreflang:null");
        if(v)reached.push(v);
      }
      check(JSON.stringify(reached)===JSON.stringify(['en','ko','ja','zh-Hans']),label+' Tab reachability '+JSON.stringify(reached));
    }
    records.push({label,url,initial:r,final:await measure()});
    if(process.env.OMH_TEST_EVIDENCE){
      const shot=await cmd('Page.captureScreenshot',{format:'png'});
      fs.writeFileSync(path.join(process.env.OMH_TEST_EVIDENCE,label+'.png'),Buffer.from(shot.data,'base64'));
    }
  }
})().catch(e=>failures.push(e.stack)).finally(async()=>{
  if(process.env.OMH_TEST_EVIDENCE)fs.writeFileSync(path.join(process.env.OMH_TEST_EVIDENCE,process.env.OMH_TEST_MODE+(process.env.OMH_TEST_SMOKE?'-smoke':'')+'.json'),JSON.stringify({records,failures,scope:'local UI only; HTTPS blocked, not network approval'},null,2));
  console.log(JSON.stringify({views:records.length,failures}));
  chrome.kill();server.close();process.exitCode=failures.length?1:0;
});
setTimeout(()=>{console.error('Browser regression timed out');chrome.kill();server.close();process.exit(2)},90000).unref();
"""


@unittest.skipUnless(os.environ.get("OMH_TEST_CHROMIUM") and shutil.which("node"),
                     "Set OMH_TEST_CHROMIUM to run optional local browser regressions")
class LocaleControlsBrowserTests(unittest.TestCase):
    def run_browser(self, mode):
        import tempfile
        with tempfile.TemporaryDirectory(prefix="locale-controls-") as profile:
            env = dict(os.environ, OMH_TEST_PROFILE=profile, OMH_TEST_MODE=mode)
            env.setdefault("OMH_TEST_SITE", str(ROOT / "site"))
            if env.get("OMH_TEST_EVIDENCE"):
                Path(env["OMH_TEST_EVIDENCE"]).mkdir(parents=True, exist_ok=True)
            result = subprocess.run(["node", "-e", BROWSER_TEST], env=env,
                                    capture_output=True, text=True, timeout=100)
            if env.get("OMH_TEST_EVIDENCE"):
                Path(env["OMH_TEST_EVIDENCE"], mode + "-runtime.log").write_text(
                    result.stdout + result.stderr)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertGreater(json.loads(result.stdout)["views"], 0)

    def test_mobile_button_stays_inside_viewport(self):
        self.run_browser("button")

    def test_no_script_links_are_visible_and_tabbable(self):
        self.run_browser("noscript")

    def test_keyboard_events_are_handled_once(self):
        self.run_browser("keyboard")


if __name__ == "__main__":
    unittest.main()
