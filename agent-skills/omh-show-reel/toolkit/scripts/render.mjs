/* MIT; Copyright (c) 2026 Minho Hwang (revfactory).
 * Modified for OMH from revfactory/showreel@64521220a2f8e91cb9894400c48c15b7f45205d6 scripts/render.mjs.
 * Explicit local Puppeteer adapter; realpath allowlist replaces prefix server. Upstream quality
 * flags kept: --scale (deviceScaleFactor; >1 supersamples back to the page size), --sub/--shutter
 * (sub-frame motion blur), --crf 16, --preset, --from/--to, --every; serial capture piped to FFmpeg (openSink).
 * Added: awaited asynchronous seeks, local ES modules/import maps/wasm/GLB/HDR/KTX2, exact FFmpeg-extracted video
 * layers (REEL.video), and --fps for a lower-rate draft.
 * Frame-clock throttling is off (browserArgs): capture waits on the seek, not on a vsync tick.
 * Full permission/warranty: ../LICENSE.upstream. Not imported or executed by OMH core. */
import fs from 'node:fs';
import path from 'node:path';
import http from 'node:http';
import crypto from 'node:crypto';
import {createRequire} from 'node:module';
import {fileURLToPath} from 'node:url';
import {spawn} from 'node:child_process';
import {once} from 'node:events';
import {glyphChecker,assertGlyphs} from './font-coverage.mjs';

const hash=data=>crypto.createHash('sha256').update(data).digest('hex');
const MIME={'.html':'text/html; charset=utf-8','.js':'text/javascript; charset=utf-8','.mjs':'text/javascript; charset=utf-8','.wasm':'application/wasm',
  '.glb':'model/gltf-binary','.gltf':'model/gltf+json','.bin':'application/octet-stream','.hdr':'image/vnd.radiance','.exr':'image/x-exr','.ktx2':'image/ktx2',
  '.jpeg':'image/jpeg','.webp':'image/webp','.avif':'image/avif','.gif':'image/gif','.glsl':'text/plain; charset=utf-8','.txt':'text/plain; charset=utf-8','.json':'application/json','.ttf':'font/ttf','.otf':'font/otf','.woff':'font/woff','.woff2':'font/woff2','.png':'image/png','.jpg':'image/jpeg','.svg':'image/svg+xml','.css':'text/css','.wav':'audio/wav'};

const VIDEO_TYPES=new Set(['.mp4','.mov','.m4v','.webm','.mkv']);
const isVideo=name=>VIDEO_TYPES.has(path.extname(name).toLowerCase());
const VIDEO_ROUTE='__video';
const MIB=1024*1024;
/* 4096 files hold a 90 s image sequence at 30 fps (2700) with room for the page. Files are held in memory so a render
 * cannot see an edit made while it runs; videos are streamed through the hash instead and have their own byte limit. */
export const LIMITS={files:4096,fileBytes:32*MIB,totalBytes:1024*MIB,videoBytes:4096*MIB,videoPixels:20e9};
const LIMIT_TEXT=`at most ${LIMITS.files} render_files and ${LIMITS.totalBytes/MIB} MiB in total, videos excluded (videos: ${LIMITS.videoBytes/MIB} MiB in total)`;

const BT709_TAGS='format=yuv420p,setparams=range=limited:color_primaries=bt709:color_trc=bt709:colorspace=bt709';
/* Default: BT.709 matrix and limited range only, so a page's #101010 decodes as #101010 (browsers and
 * most players show those code values). A player that applies the BT.709 transfer curve itself, such as
 * QuickTime, shows darks slightly lighter than the page. zscale converts the sRGB transfer instead:
 * it targets such a pipeline, but lifts #101010 to about #1c1c1c everywhere else. */
export const COLOR_FILTERS={
  swscale:'scale=out_color_matrix=bt709:out_range=tv:flags=bicubic+accurate_rnd+full_chroma_int,'+BT709_TAGS,
  zscale:'zscale=pin=bt709:tin=iec61966-2-1:min=gbr:rin=full:p=bt709:t=bt709:m=bt709:r=limited,'+BT709_TAGS,
};

export function systemAlias(component) {
  // macOS ships /etc, /tmp and /var (home of the default temp dir) as links into /private. Only
  // root can create a top-level entry, so trust exactly those three, linked to the same name.
  const name=path.basename(component);
  if(process.platform!=='darwin'||path.dirname(component)!=='/'||!['etc','tmp','var'].includes(name))return false;
  try {return ['private/'+name,'/private/'+name].includes(fs.readlinkSync(component));}
  catch {return false;}
}

export function noLinks(candidate,root) {
  // The root's own parent, the root and every component below it. Without a root the path's
  // folder is the root; above it is the operator's own layout (macOS temp dirs sit under /var).
  const absolute=path.resolve(candidate),base=root===undefined?path.dirname(absolute):path.resolve(root);
  const rel=path.relative(base,absolute);
  if(rel==='..'||rel.startsWith('..'+path.sep)||path.isAbsolute(rel))throw Error('path escapes its root: '+absolute);
  const chain=[path.dirname(base),base];let cursor=base;
  for(const part of rel?rel.split(path.sep):[]){cursor=path.join(cursor,part);chain.push(cursor);}
  for(const component of chain) {
    try {if(fs.lstatSync(component).isSymbolicLink()&&!systemAlias(component))throw Error('symlink refused: '+component);}
    catch(e){if(e.code!=='ENOENT')throw e;}
  }
  return absolute;
}

export function resolveAsset(root,relative,allowed) {
  if(typeof relative!=='string'||!relative||relative.length>512||relative.split('/').some(p=>!p||p==='.'||p==='..'||p!==p.trim()||!/^[-\p{L}\p{M}\p{N}._ @+,()[\]]+$/u.test(p)))throw Error('unsafe asset path: '+relative);
  if(!allowed.has(relative))throw Error('undeclared asset: '+relative);
  const base=fs.realpathSync(noLinks(root)),target=fs.realpathSync(noLinks(path.join(base,relative),base));
  const rel=path.relative(base,target);
  if(rel.startsWith('..'+path.sep)||rel==='..'||path.isAbsolute(rel)||!fs.statSync(target).isFile())throw Error('asset escapes root');
  if(!isVideo(relative)&&fs.statSync(target).size>LIMITS.fileBytes)throw Error('asset exceeds 32 MiB: '+relative);
  // The caller's spelling of the root, not its realpath: above the root is the operator's layout.
  return path.join(path.resolve(root),relative);
}

const fileStamp=file=>{const s=fs.statSync(file,{bigint:true});return [s.dev,s.ino,s.size,s.mtimeNs].join(':');};

export function snapshotAssets(root,names,maxTotal=LIMITS.totalBytes,maxVideo=LIMITS.videoBytes){
  const allowed=new Set(names),buffers={},inputs={},videos={};let total=0,videoTotal=0;
  for(const name of allowed){
    const file=resolveAsset(root,name,allowed),size=fs.statSync(file).size;
    if(isVideo(name))videoTotal+=size;else total+=size;
    if(total>maxTotal||videoTotal>maxVideo)throw Error(`render input byte limit passed at ${name}: ${LIMIT_TEXT}`);
    if(isVideo(name)){
      const stamp=fileStamp(file),digest=crypto.createHash('sha256'),chunk=Buffer.allocUnsafe(4*MIB),fd=fs.openSync(file,'r');
      try{for(let n;(n=fs.readSync(fd,chunk,0,chunk.length,null))>0;)digest.update(chunk.subarray(0,n));}finally{fs.closeSync(fd);}
      inputs[name]=digest.digest('hex');videos[name]={file,stamp};
    }else{const data=fs.readFileSync(file);buffers[name]=data;inputs[name]=hash(data);}
  }
  return {buffers,inputs,videos,total_bytes:total,video_bytes:videoTotal};
}

const REPORT_ROUTE='/__policy-report';
export function contentPolicy(html='') {
  // An import map can only be inline, so allow exactly the maps in this page by hash; other inline script stays blocked.
  // Only the type attribute itself makes a map, and only a JSON object is admitted: a hash also admits any script with the same text.
  // blob:/data: carry a GLB's embedded textures and loader workers; nothing outside this origin becomes reachable.
  const isMap=(attributes,body)=>{
    const type=[...attributes.matchAll(/([^\s"'>\/=]+)(?:\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s"'=<>`]+)))?/g)].find(m=>m[1].toLowerCase()==='type');
    if((type?.[2]??type?.[3]??type?.[4])?.toLowerCase()!=='importmap')return false;
    try{const map=JSON.parse(body);return map!==null&&typeof map==='object'&&!Array.isArray(map);}catch{return false;}
  };
  const maps=[...html.matchAll(/<script(?=[\s\/>])((?:"[^"]*"|'[^']*'|[^'">])*)>([\s\S]*?)<\/script\s*>/gi)].filter(m=>isMap(m[1],m[2]))
    .map(m=>` 'sha256-${crypto.createHash('sha256').update(m[2].replace(/\r\n?/g,'\n')).digest('base64')}'`).join('');
  return `default-src 'none'; script-src 'self' 'wasm-unsafe-eval'${maps}; style-src 'self' 'unsafe-inline'; font-src 'self'; img-src 'self' blob: data:; connect-src 'self' blob: data:; media-src 'self'; frame-src 'none'; worker-src 'self' blob:; report-uri ${REPORT_ROUTE}`;
}

export function refusedAddress(body) {
  // The outside address a policy report names, or null. Refused inline script and eval have no address; the page console reports those.
  try{const blocked=JSON.parse(body)['csp-report']['blocked-uri'];return /^(https?|wss?):/i.test(blocked)?blocked:null;}catch{return null;}
}

export function declaredNames(names) {
  // One spelling of an accented or Hangul name may be composed (NFC) and another decomposed (NFD): both mean the listed file.
  const listed=new Map(names.map(name=>[name.normalize('NFC'),name]));
  return name=>listed.get(String(name).normalize('NFC'))??name;
}

export function frameRuns(indices,limit=64) {
  // Sorted source-frame numbers as [first,last] runs for one FFmpeg select, bridging small gaps to keep it short.
  for(let gap=1;;gap*=2){
    const runs=[];
    for(const i of indices){const last=runs.at(-1);if(last&&i-last[1]<=gap)last[1]=i;else runs.push([i,i]);}
    if(runs.length<=limit)return runs;
  }
}

export function describeVideo(name,stream,times) {
  // Display geometry (rotation and pixel shape applied) and frame times counted from the first frame.
  if(!stream||!times.length||times.some(t=>!Number.isFinite(t)))throw Error('video has no readable picture or frame times: '+name);
  if(['smpte2084','arib-std-b67'].includes(stream.color_transfer))throw Error('HDR video needs an SDR conversion first: '+name);
  const [sn,sd]=(stream.sample_aspect_ratio||'1:1').split(':').map(Number),turn=(stream.side_data_list||[]).find(x=>x.rotation!==undefined)?.rotation||0;
  let width=Math.max(1,Math.round(stream.width*(sn>0&&sd>0?sn/sd:1))),height=stream.height;
  if(Math.abs(turn)%180===90)[width,height]=[height,width];
  const [n,d]=(stream.avg_frame_rate||'').split('/').map(Number),shifted=times.map(t=>Number((t-times[0]).toFixed(6)));
  if(shifted.some((t,i)=>i&&t<shifted[i-1]))throw Error('video frame times go backwards: '+name);
  const step=n>0&&d>0?d/n:(shifted.length>1?shifted.at(-1)/(shifted.length-1):1/30);
  // Untagged footage: the height rule browsers and players use.
  const matrix={bt709:'bt709',smpte170m:'smpte170m',bt470bg:'bt470bg',bt2020nc:'bt2020',fcc:'fcc',smpte240m:'smpte240m'}[stream.color_space]||(stream.height>=720?'bt709':'smpte170m');
  return {width,height,duration:Number((shifted.at(-1)+step).toFixed(6)),times:shifted,matrix,alpha:/^(yuva|rgba|bgra|argb|abgr|gbrap|ya\d)/.test(stream.pix_fmt||'')};
}

export function validateConfig(c) {
  const finite=(x,lo,hi)=>typeof x==='number'&&Number.isFinite(x)&&x>=lo&&x<=hi;
  if(!finite(c.duration,1/60,600)||!finite(c.fps,1,60)||!Number.isInteger(c.duration*c.fps)||c.duration*c.fps>36000)throw Error('invalid duration/fps/frames');
  if(![c.width,c.height].every(x=>finite(x,16,4096)&&Number.isInteger(x)&&x%2===0)||c.width*c.height*c.duration*c.fps>20e9)throw Error('invalid dimensions/pixel budget');
  if(Array.isArray(c.render_files)&&c.render_files.length>LIMITS.files)throw Error(`render_files lists ${c.render_files.length} files: ${LIMIT_TEXT}`);
  if(!Array.isArray(c.render_files)||!c.render_files.length||new Set(c.render_files.map(x=>x.normalize('NFC').toLowerCase())).size!==c.render_files.length)throw Error('explicit unique render_files required');
  if(c.cuts!==undefined&&(!Array.isArray(c.cuts)||c.cuts.length>4096||
    c.cuts.some((cut,i)=>!finite(cut,0,c.duration)||cut<=0||cut>=c.duration||(i>0&&cut<=c.cuts[i-1]))))throw Error('invalid cuts: strictly increasing numbers inside duration required (max 4096)');
}

export function shutterTimes(t, fps, sub, shutter, cuts, end) {
  // Preserve the original arithmetic and edge clamping for projects without cuts.
  if(!cuts?.length)return Array.from({length:sub},(_,k)=>Math.max(0,Math.min(end-1e-4,t+((k+.5)/sub-.5)*shutter/fps)));
  let start=0,stop=end;
  for(const cut of cuts){if(cut<=t)start=cut;else {stop=Math.min(stop,cut);break;}}
  // Move the whole exposure, not individual samples, to preserve uniform spacing.
  // A short shot uses its full interval; equality at a cut belongs to the new shot.
  const width=Math.min(shutter/fps,stop-start);
  const left=Math.max(start,Math.min(stop-width,t-width/2));
  // The guard keeps rounded midpoints strictly below a cut, even for tiny shots.
  const upper=Math.max(start,Math.min(end-1e-4,stop-Number.EPSILON*Math.max(1,Math.abs(stop))));
  return Array.from({length:sub},(_,k)=>Math.max(start,Math.min(upper,left+(k+.5)*width/sub)));
}

export function browserArgs(origin,port) {
  // Every capture already waits on the seek, fonts, images and a compositor screenshot. Without the
  // last two flags each screenshot also waits for the next vsync tick, which costs ~120 ms a frame
  // at 1080p even on a blank page. A seek captured on its own gives the same pixels either way.
  // Checker imaging lets a large image paint blank first and fill in later; a capture must have it decoded.
  return [`--proxy-server=${origin}`,`--proxy-bypass-list=<-loopback>;127.0.0.1:${port}`,'--force-color-profile=srgb','--hide-scrollbars','--disable-lcd-text','--font-render-hinting=none','--disable-background-networking','--disable-component-update','--disable-sync','--no-first-run','--disable-default-apps','--mute-audio',
    '--disable-gpu-vsync','--disable-frame-rate-limit','--disable-checker-imaging'];
}

export function captureSettings(options,config) {
  const num=(key,fallback)=>options[key]===undefined?fallback:Number(options[key]);
  const scale=num('scale',1),sub=num('sub',1),shutter=num('shutter',.5),crf=num('crf',16),preset=options.preset??'medium',color=options.color??'swscale';
  if(!Number.isFinite(scale)||scale<.25||scale>4||!Number.isInteger(sub)||sub<1||sub>16||!Number.isFinite(shutter)||shutter<0||shutter>1||!Number.isInteger(crf)||crf<0||crf>51)throw Error('invalid scale/sub/shutter/crf');
  if(!['ultrafast','superfast','veryfast','faster','fast','medium','slow','slower','veryslow'].includes(preset)||!Object.hasOwn(COLOR_FILTERS,color))throw Error('invalid preset/color');
  const from=num('from',0),to=num('to',config.duration),fps=num('fps',config.fps);
  if(!Number.isFinite(fps)||fps<1||fps>config.fps)throw Error('invalid --fps: 1 up to the project fps, for a draft');
  if(!Number.isFinite(from)||!Number.isFinite(to)||from<0||to>config.duration||to<=from)throw Error('invalid --from/--to');
  // Supersampling (scale>1) resamples back to the page size; a draft (scale<1) stays small like upstream.
  const even=x=>2*Math.max(8,Math.round(x/2));
  const outWidth=scale>=1?config.width:even(config.width*scale),outHeight=scale>=1?config.height:even(config.height*scale);
  return {scale,sub,shutter,crf,preset,color,from,to,fps,outWidth,outHeight};
}

/* Chrome writes a screenshot as an rgb24 or an rgba PNG and can change between them inside one film. FFmpeg rebuilds
 * its filter graph at such a change, which restarts tmix, select and setpts and drops frames. So a first process only
 * decodes to one pixel format, where a rebuild loses nothing, and a second one filters and encodes. Stills are
 * written by the first process alone. */
export function openSink(ffmpeg,{capture,count,stills,partial,staged,maxBytes,cancelled=()=>false}) {
  if(cancelled())throw Error('cancelled before the encoder');
  const stages=[];
  const start=(name,args,stdio)=>{
    const proc=spawn(ffmpeg,['-v','error','-nostdin',...args],{stdio});let stderr='';
    proc.stderr.on('data',b=>{stderr+=b;if(stderr.length>2e6)proc.kill('SIGKILL');});
    const done=new Promise(resolve=>{proc.once('error',e=>resolve(String(e)));proc.once('close',(code,signal)=>resolve(code===0?null:`${name} failed ${code??signal}: ${stderr.slice(-4000)}`));});
    stages.push({proc,done});return proc;
  };
  const rate=String(stills?1:capture.fps*capture.sub);
  const decode=['-f','image2pipe','-c:v','png','-framerate',rate,'-i','pipe:0','-fps_mode','passthrough','-pix_fmt','rgb24'];
  let reader;
  if(stills)reader=start('still writer',[...decode,'-start_number','0',path.join(partial.replaceAll('%','%%'),'%06d.png')],['pipe','ignore','pipe']);
  else {
    const blur=capture.sub>1?`format=gbrp,tmix=frames=${capture.sub},select='not(mod(n+1\\,${capture.sub}))',setpts=N/(${capture.fps}*TB),`:'';
    const resample=capture.scale!==1?`scale=${capture.outWidth}:${capture.outHeight}:flags=lanczos,`:'';
    reader=start('capture decoder',[...decode,'-c:v','rawvideo','-f','nut','pipe:1'],['pipe','pipe','pipe']);
    start('encoder',['-n','-f','nut','-r',rate,'-i','pipe:0','-vf',blur+resample+COLOR_FILTERS[capture.color],'-r',String(capture.fps),'-frames:v',String(count),'-c:v','libx264','-preset',capture.preset,'-crf',String(capture.crf),'-pix_fmt','yuv420p','-color_range','tv','-color_primaries','bt709','-color_trc','bt709','-colorspace','bt709','-movflags','+faststart','-fs',String(maxBytes),staged],[reader.stdout,'ignore','pipe']);
    // The encoder reads the decoder directly; drop this process's copy so that neither waits for the other after a failure.
    reader.stdout.destroy();
  }
  const done=Promise.all(stages.map(x=>x.done)).then(all=>{const failed=all.filter(Boolean).reverse();if(failed.length)throw Error(failed.join('; '));});
  done.catch(()=>{});
  return {input:reader.stdin,done,async kill(){for(const {proc} of stages)proc.kill('SIGKILL');await done.catch(()=>{});}};
}

export async function render(options) {
  // Execution currently verified on macOS. Refuse unexercised process cleanup paths rather than advertise portability.
  if(process.platform!=='darwin')throw Error('HOLD: optional rendering execution validated only on macOS; data installation remains portable');
  // As upstream, the served root is the reel folder's parent (the project), so scenes reach ../assets and ../audio.
  const reel=fs.realpathSync(noLinks(options.dir)),root=path.dirname(reel),out=noLinks(options.out);
  const page=path.relative(root,path.join(reel,'index.html')).split(path.sep).join('/');
  const seconds=Number(options.timeout??1800),seekSeconds=Number(options['seek-timeout']??30),maxBytes=Number(options['max-output-bytes']??536870912);
  if(!Number.isFinite(seconds)||seconds<1||seconds>21600||!Number.isInteger(maxBytes)||maxBytes<1024||maxBytes>536870912||!Number.isFinite(seekSeconds)||seekSeconds<.1||seekSeconds>600)throw Error('invalid timeout/output limit');
  for(const suffix of ['', '.receipt.json', '.failure.json'])if(fs.existsSync(out+suffix))throw Error('existing output/receipt refused; no exists-only resume');
  if(out===root)throw Error('output must not be the served root');
  const config=JSON.parse(fs.readFileSync(resolveAsset(root,'project.json',new Set(['project.json'])),'utf8'));
  validateConfig(config);
  const allowed=new Set(config.render_files),declared=declaredNames(config.render_files),snapshot=snapshotAssets(root,config.render_files),inputs=snapshot.inputs;
  if(config.render_files.some(x=>x.split('/')[0]===VIDEO_ROUTE))throw Error('reserved render_files folder: '+VIDEO_ROUTE);
  if(!allowed.has(page))throw Error('render_files must declare the page: '+page);
  if(allowed.has(path.relative(root,out).split(path.sep).join('/')))throw Error('output must not be a declared render file');
  const capture=captureSettings(options,config);
  const first=Math.round(capture.from*capture.fps),frames=Math.max(1,Math.round(capture.to*capture.fps)-first);
  if(config.width*config.height*capture.scale**2*frames*capture.sub>100e9)throw Error('capture pixel budget exceeded (scale/sub)');
  for(const [name,digest] of Object.entries(config.input_sha256||{}))if(inputs[declared(name)]!==digest)throw Error('stale asset/font digest: '+name);
  if(!config.fonts?.length)throw Error('HOLD: explicit fonts required');
  const glyphChecks=config.fonts.map(f=>{const data=snapshot.buffers[declared(f.file)];if(!data)throw Error('undeclared font');return glyphChecker(data);});
  for(const run of config.texts||[])assertGlyphs(run.text,glyphChecks);
  const sourceDigest=hash(JSON.stringify(Object.entries(inputs).sort()));
  const require=createRequire(path.join(path.resolve(options['dependency-root']),'omh-explicit-adapter.cjs'));
  const puppeteer=require('puppeteer-core');
  const dependencyVersion=require('puppeteer-core/package.json').version;
  const stills=Boolean(options.stills||options.every);
  let times;
  if(options.stills)times=options.stills.split(',').map(Number);
  else if(options.every){const step=Number(options.every);if(!Number.isFinite(step)||step<=0)throw Error('invalid --every');times=[];for(let t=capture.from;t<capture.to-1e-6&&times.length<=36000;t+=step)times.push(Number(t.toFixed(3)));}
  else times=Array.from({length:frames},(_,i)=>(first+i)/capture.fps);
  if(!times.length||times.length>36000||times.some(t=>!Number.isFinite(t)||t<0||t>=config.duration))throw Error('invalid still times');
  // Average sub-frame captures within the output frame's own shot, never across a cut.
  // Each shot is [sample time, output frame time]; footage follows the latter.
  const shots=stills?times.map(t=>[t,t]):times.flatMap(t=>shutterTimes(t,capture.fps,capture.sub,capture.shutter,config.cuts,capture.to).map(x=>[x,t]));
  fs.mkdirSync(path.dirname(out),{recursive:true});
  const partial=fs.mkdtempSync(out+'.partial-'),footage=path.join(partial,'footage'),footageFrames=new Map(),sources={},footageUse={};
  let server,browser,child,sink,deadline,timeoutReject,launching;
  let browserPid=null,loopbackPort=null,cancelled=false;
  let error=null,receipt=null,bytes=0;
  const cleanup={browser_closed:false,server_closed:false,children_reaped:false};
  const failures=[];
  const timeout=new Promise((_,reject)=>{timeoutReject=reject;deadline=setTimeout(()=>reject(Error('render timeout')),seconds*1000);});
  // Held until the failure file is written, so a second Ctrl-C cannot end the process between its children and that file.
  // Once cleanup has begun, another signal only hurries the browser along.
  const signals=['SIGINT','SIGTERM','SIGHUP'];
  const interrupt=signal=>{timeoutReject(Error('cancelled: '+signal));if(cancelled)browser?.process()?.kill('SIGKILL');};
  const release=()=>signals.forEach(signal=>process.removeListener(signal,interrupt));
  signals.forEach(signal=>process.on(signal,interrupt));
  async function run(executable,args) {
    if(cancelled)throw Error('cancelled before subprocess');
    return await new Promise((resolve,reject)=>{
      child=spawn(executable,args,{stdio:['ignore','pipe','pipe']});let stdout='',stderr='';
      child.stdout.on('data',b=>{stdout+=b;if(stdout.length>2e6){child.kill('SIGKILL');reject(Error('subprocess output bound'));}});
      child.stderr.on('data',b=>{stderr+=b;if(stderr.length>2e6){child.kill('SIGKILL');reject(Error('subprocess stderr bound'));}});
      child.once('error',reject);child.once('close',code=>{child=null;code===0?resolve(stdout):reject(Error('subprocess failed '+code+': '+stderr.slice(-4000)));});
    });
  }
  async function probeVideos(){
    const guard=['-v','error','-protocol_whitelist','file','-format_whitelist','mov,matroska'];
    for(const [i,[name,{file}]] of Object.entries(snapshot.videos).entries()){
      const probe=JSON.parse(await run(options.ffprobe,[...guard,'-select_streams','v:0','-show_streams','-of','json',file]));
      const rows=await run(options.ffprobe,[...guard,'-select_streams','v:0','-show_entries','frame=best_effort_timestamp_time','-of','csv=p=0',file]);
      sources[name]={id:String(i),...describeVideo(name,probe.streams?.[0],rows.split('\n').filter(x=>x.trim()).map(x=>parseFloat(x)))};
    }
  }
  async function extractVideos(need){
    let pixels=0;const jobs=[];
    for(const [name,v] of Object.entries(sources)){
      const wanted=need[v.id]||[];if(!wanted.length)continue;
      const runs=frameRuns(wanted),indices=runs.flatMap(([a,b])=>Array.from({length:b-a+1},(_,k)=>a+k));
      pixels+=indices.length*v.width*v.height;jobs.push({name,v,wanted,runs,indices});
    }
    if(pixels>LIMITS.videoPixels)throw Error('video layers need too many source pixels; trim in/out or scale the source down first');
    for(const {name,v,wanted,runs,indices} of jobs){
      const dir=path.join(footage,v.id);fs.mkdirSync(dir,{recursive:true});
      // Timestamps are not used here: frame n of this decode is entry n of the probed time table.
      const filter=`select='${runs.map(([a,b])=>`between(n,${a},${b})`).join('+')}',scale=${v.width}:${v.height}:in_color_matrix=${v.matrix}:flags=bicubic+accurate_rnd+full_chroma_int+full_chroma_inp,format=${v.alpha?'rgba':'rgb24'}`;
      await run(options.ffmpeg,['-v','error','-nostdin','-n','-protocol_whitelist','file','-format_whitelist','mov,matroska','-i',snapshot.videos[name].file,
        '-map','0:v:0','-vf',filter,'-fps_mode','passthrough','-frames:v',String(indices.length),'-compression_level','1','-start_number','0',path.join(dir,'%06d.png')]);
      if(fs.readdirSync(dir).length!==indices.length)throw Error('video extraction gave the wrong number of frames: '+name);
      if(fileStamp(snapshot.videos[name].file)!==snapshot.videos[name].stamp)throw Error('video changed during the render: '+name);
      indices.forEach((n,k)=>footageFrames.set(`${VIDEO_ROUTE}/${v.id}/${n}.png`,path.join(dir,String(k).padStart(6,'0')+'.png')));
      footageUse[name]={source_frames:v.times.length,first:wanted[0],last:wanted.at(-1),distinct:wanted.length};
    }
  }
  const settle=async(label,work)=>{
    let timer;
    const late=new Promise((_,reject)=>{timer=setTimeout(()=>reject(Error(`${label}: did not finish in ${seekSeconds} s (--seek-timeout)`)),seekSeconds*1000);});
    try{return await Promise.race([work,late]);}
    catch(e){throw String(e.message).startsWith(label)?e:Error(`${label}: ${e.message}`);}
    finally{clearTimeout(timer);}
  };
  async function execute(){
    const policy=contentPolicy(snapshot.buffers[page].toString('utf8'));
    await probeVideos();
    server=http.createServer((req,res)=>{
      try {
        if(!req.url.startsWith('/'))throw Error('proxy request refused');
        if(req.url==='/favicon.ico'){res.writeHead(204);res.end();return;}
        if(req.url===REPORT_ROUTE&&req.method==='POST'){
          // The browser's own report of a refusal: the only trace of one inside a worker, which the page's request events do not cover.
          let body='';
          req.on('data',chunk=>{if(body.length<65536)body+=chunk;});
          req.on('end',()=>{const address=refusedAddress(body);if(address)failures.push('external request refused: '+address);res.writeHead(204);res.end();});
          return;
        }
        const pathname=new URL(req.url,'http://127.0.0.1').pathname;
        const name=pathname==='/'?page:declared(decodeURIComponent(pathname.slice(1)));
        const extracted=footageFrames.get(name);
        if(extracted===undefined&&isVideo(name))throw Error(`${name}: a video cannot be played in a render; draw it with REEL.video`);
        const file=extracted??resolveAsset(root,name,allowed),data=extracted===undefined?snapshot.buffers[name]:fs.readFileSync(extracted);
        if(req.method!=='GET'||req.headers.range)throw Error('only bounded full GET supported; range requests refused');
        res.writeHead(200,{'Content-Type':MIME[path.extname(file)]||'application/octet-stream','Content-Length':data.length,'Cache-Control':'no-store','Content-Security-Policy':policy});
        res.end(data);
      }catch(e){failures.push(String(e));res.writeHead(403);res.end('refused');}
    });
    // Browser-wide denying proxy: popups/other targets cannot bypass the primary
    // page interceptor. Only this exact loopback asset origin bypasses it.
    server.on('connect',(request,socket)=>{failures.push('proxy CONNECT refused');socket.end('HTTP/1.1 403 Forbidden\r\nConnection: close\r\n\r\n');});
    await new Promise((resolve,reject)=>{server.once('error',reject);server.listen(0,'127.0.0.1',resolve);});
    loopbackPort=server.address().port;
    const origin=`http://127.0.0.1:${loopbackPort}`;
    // Puppeteer's own signal handlers would exit before the cleanup below.
    launching=puppeteer.launch({executablePath:noLinks(options.browser),headless:true,handleSIGINT:false,handleSIGTERM:false,handleSIGHUP:false,timeout:Math.min(seconds*1000,30000),protocolTimeout:Math.min(seconds,seekSeconds+30)*1000,
      args:browserArgs(origin,loopbackPort)});
    browser=await launching;browserPid=browser.process().pid;
    if(cancelled)throw Error('cancelled after browser launch');
    const browserVersion=await browser.version();
    const tab=await browser.newPage();
    await tab.setViewport({width:config.width,height:config.height,deviceScaleFactor:capture.scale});
    await tab.setRequestInterception(true);
    tab.on('request',request=>{
      const url=request.url();
      if(url.startsWith('data:')||url.startsWith(`blob:${origin}/`))request.continue();
      else if(!url.startsWith(origin+'/')){failures.push('external request refused: '+url);request.abort();}
      else request.continue();
    });
    tab.on('pageerror',e=>failures.push('pageerror: '+String(e)));
    tab.on('requestfailed',r=>failures.push('requestfailed: '+r.url()));
    tab.on('console',m=>{if(m.type()==='error')failures.push('console: '+m.text());});
    // The page places footage by these frame times; the frames themselves are extracted once it says which it needs.
    await tab.evaluateOnNewDocument(v=>{globalThis.__videos=v;},Object.fromEntries(Object.entries(sources).map(([name,{id,width,height,duration,times:at}])=>[name.normalize('NFC'),{id,width,height,duration,times:at}])));
    await tab.goto(origin+'/'+page+'?render=1',{waitUntil:'load',timeout:Math.min(seconds*1000,30000)});
    let watch;const refused=new Promise((_,reject)=>{watch=setInterval(()=>{if(failures.length)reject(Error('page failed while loading'));},100);});
    try{await Promise.race([tab.waitForFunction(()=>globalThis.__ready===true||globalThis.__error,{timeout:Math.min(seconds,Math.max(30,seekSeconds))*1000}),refused]);}
    finally{clearInterval(watch);}
    const state=await tab.evaluate(()=>({error:globalThis.__error,meta:globalThis.__meta}));
    if(state.error)throw Error(state.error);
    if(['width','height','duration','fps'].some(k=>state.meta[k]!==config[k]))throw Error('page/source metadata mismatch');
    if(Object.keys(sources).length){
      await extractVideos(await tab.evaluate(pairs=>globalThis.__video?.plan(pairs)??{},shots));
      await tab.evaluate(()=>{if(globalThis.__video)globalThis.__video.open=true;});
    }
    // Before frame 0: every declared face, <img> and CSS background or mask image is loaded and decoded.
    await settle('page assets',tab.evaluate(async()=>{
      await Promise.all([...document.fonts].map(f=>f.load()));
      await document.fonts.ready;
      const urls=new Set();
      for(const el of document.querySelectorAll('*')){const style=getComputedStyle(el);for(const v of [style.backgroundImage,style.maskImage])for(const m of (v||'').matchAll(/url\("([^"#][^"]*)"\)/g))urls.add(m[1]);}
      const decode=(im,name)=>im.decode().catch(()=>{throw Error('image did not decode: '+name);});
      await Promise.all([...[...document.images].map(im=>decode(im,im.currentSrc||im.src)),...[...urls].map(u=>{const im=new Image();im.src=u;return decode(im,u);})]);
    }));
    const staged=path.join(partial,'encoded.mp4');
    sink=openSink(options.ffmpeg,{capture,count:times.length,stills,partial,staged,maxBytes,cancelled:()=>cancelled});
    sink.input.on('error',e=>failures.push('capture stream: '+String(e)));
    for(let i=0;i<shots.length;i++){
      if(failures.length)throw Error(failures.join('; '));
      const [sample,frameTime]=shots[i],label=stills?`still ${i} (t=${frameTime} s)`:`frame ${Math.floor(i/capture.sub)} (t=${Number(frameTime.toFixed(4))} s)`;
      await settle(label,tab.evaluate(async(t,frame)=>{
        await globalThis.__seek(t,frame);
        await document.fonts.ready;
        if([...document.fonts].some(f=>f.status!=='loaded'))throw Error('font not ready');
        await Promise.all([...document.images].map(im=>im.decode()));
        if([...document.images].some(im=>!im.naturalWidth))throw Error('image missing');
        document.body.getBoundingClientRect();
        // screenshot() flushes the synchronous canvas/DOM mutations through compositor capture.
        if(document.getAnimations().some(a=>a.playState==='running'))throw Error('nondeterministic running animation refused');
      },sample,frameTime));
      if(stills||i%capture.sub===0)assertGlyphs(await tab.evaluate(()=>document.body.innerText),glyphChecks);
      const buffer=await tab.screenshot({type:'png',captureBeyondViewport:false,omitBackground:false,optimizeForSpeed:true});
      if(stills){bytes+=buffer.length;if(bytes>maxBytes)throw Error('capture output byte limit');}
      if(!sink.input.write(buffer))await Promise.race([once(sink.input,'drain'),sink.done]);
    }
    sink.input.end();await sink.done;
    if(failures.length)throw Error(failures.join('; '));
    const versions={node:process.version,puppeteer_core:dependencyVersion,browser:browserVersion,
      adapter_sha256:hash(fs.readFileSync(fileURLToPath(import.meta.url))),
      node_sha256:hash(fs.readFileSync(process.execPath)),browser_sha256:hash(fs.readFileSync(options.browser)),
      ffmpeg:(await run(options.ffmpeg,['-version'])).split('\n')[0],ffprobe:(await run(options.ffprobe,['-version'])).split('\n')[0],
      ffmpeg_sha256:hash(fs.readFileSync(options.ffmpeg)),ffprobe_sha256:hash(fs.readFileSync(options.ffprobe))};
    if(stills){
      const written=fs.readdirSync(partial).filter(name=>name.endsWith('.png'));
      if(written.length!==times.length)throw Error(`still count mismatch: expected ${times.length}, got ${written.length}`);
      if(written.reduce((sum,name)=>sum+fs.statSync(path.join(partial,name)).size,0)>maxBytes)throw Error('capture output byte limit');
      receipt={status:'PASS',mode:'stills',times,videos:footageUse,scale:capture.scale,source_sha256:sourceDigest,inputs,versions,limitations:['No artistic/playback/listening/native-language approval']};
    }else{
      if(fs.statSync(staged).size>maxBytes)throw Error('encoded output byte limit');
      const probed=JSON.parse(await run(options.ffprobe,['-v','error','-count_frames','-show_streams','-show_format','-of','json',staged]));
      const v=probed.streams.find(s=>s.codec_type==='video');
      if(!v||Number(v.nb_read_frames)!==times.length||v.width!==capture.outWidth||v.height!==capture.outHeight)throw Error(`decoded frame/dimension mismatch: expected ${times.length} frames at ${capture.outWidth}x${capture.outHeight}, got ${v?.nb_read_frames??0} at ${v?.width}x${v?.height}`);
      const colorTags={range:v.color_range,space:v.color_space,transfer:v.color_transfer,primaries:v.color_primaries};
      if(JSON.stringify(colorTags)!==JSON.stringify({range:'tv',space:'bt709',transfer:'bt709',primaries:'bt709'}))throw Error('encoded color mismatch');
      await run(options.ffmpeg,['-v','error','-xerror','-nostdin','-i',staged,'-f','null','-']);
      const {outWidth,outHeight,...quality}=capture;
      receipt={status:'PASS',mode:'video',decoded_frames:Number(v.nb_read_frames),width:outWidth,height:outHeight,quality,videos:footageUse,color:colorTags,source_sha256:sourceDigest,inputs,versions,artifact_sha256:hash(fs.readFileSync(staged)),bytes:fs.statSync(staged).size,limitations:['Technical verification only; artistic/playback/listening/native-language review not observed','Serial capture piped to FFmpeg; no resume/chunks/workers']};
    }
  }
  try {await Promise.race([execute(),timeout]);}
  catch(e){error=Error(String(e)+'; '+failures.join('; '));}
  finally {
    cancelled=true;
    clearTimeout(deadline);
    if(launching&&!browser){try{browser=await launching;browserPid=browser.process().pid;}catch(e){error=error||e;}}
    if(child){const active=child;active.kill('SIGKILL');await new Promise(resolve=>active.once('close',resolve));}
    if(sink)await sink.kill();
    cleanup.children_reaped=true;
    if(browser){await browser.close().catch(e=>{error=error||e;browser.process()?.kill('SIGKILL');});}
    cleanup.browser_closed=true;
    if(server){server.closeAllConnections();await new Promise(resolve=>server.close(resolve));}
    cleanup.server_closed=true;
    fs.rmSync(footage,{recursive:true,force:true});
  }
  if(!error&&failures.length)error=Error(failures.join('; '));
  if(error){
    fs.writeFileSync(out+'.failure.json',JSON.stringify({status:'HOLD',error:String(error),partial,source_sha256:sourceDigest,cleanup,browser_pid:browserPid,loopback_port:loopbackPort},null,2)+'\n',{flag:'wx'});
    release();
    throw error;
  }
  receipt.cuts=config.cuts?.length??0;
  receipt.cleanup=cleanup;
  if(stills)fs.renameSync(partial,out);
  else {fs.renameSync(path.join(partial,'encoded.mp4'),out);fs.rmdirSync(partial);}
  fs.writeFileSync(out+'.receipt.json',JSON.stringify(receipt,null,2)+'\n',{flag:'wx'});
  release();
  // Stills stay as PNGs for cut/seek QA; video frames stream to the encoder and are not retained.
  return {...receipt,partial_frames:stills?out:null};
}

const RENDER_OPTIONS=new Set(['dir','out','browser','dependency-root','ffmpeg','ffprobe','timeout','seek-timeout','max-output-bytes','stills','every','from','to','fps','scale','sub','shutter','crf','preset','color']);
export function parseArguments(argv) {
  const opts={};
  for(let i=0;i<argv.length;i+=2){const key=argv[i].replace(/^--/,'');if(!argv[i].startsWith('--')||!RENDER_OPTIONS.has(key)||!argv[i+1]||opts[key])throw Error('unknown/missing/duplicate option: '+argv[i]);opts[key]=argv[i+1];}
  for(const key of ['dir','out','browser','dependency-root','ffmpeg','ffprobe'])if(!opts[key])throw Error('explicit --'+key+' required; no dependency bootstrap');
  return opts;
}

async function main(){
  const opts=parseArguments(process.argv.slice(2));
  console.log(JSON.stringify(await render(opts)));
}
if(process.argv[1]&&path.resolve(process.argv[1])===fileURLToPath(import.meta.url))main().catch(e=>{console.error(String(e));process.exitCode=1;});
