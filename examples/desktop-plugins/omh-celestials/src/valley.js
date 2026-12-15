// Static buffers, a single directional shadow pass, and one draw per layer.
// Only the lower part of the pane gets a depth buffer. The rest remains 2D.
const valleyModels = new Map();
const valleyVertex = `#version 300 es
precision highp float;
precision highp int;
layout(location=0) in vec3 position;
layout(location=1) in vec4 color;
uniform vec4 view;
uniform vec2 camera;
uniform int part;
out vec4 pigment;
out vec3 pos;
out vec3 sunUV;
out float screenY;
void main() {
  pos=position;
  pigment=color;
  vec3 key=normalize(vec3(-.86,.68,.34));
  vec3 right=normalize(cross(vec3(0,1,0),key));
  vec3 up=cross(key,right);
  vec3 b=position-vec3(0,47,0);
  vec3 clip=vec3(dot(b,right)/214.,dot(b,up)/215.,-dot(b,key)/350.);
  sunUV=clip*.5+.5;
  if(part==2) {
    gl_Position=vec4(clip,1.);
    screenY=0.;
    return;
  }
  // Reflect the actual waterfront geometry around sea level. Only the
  // mirror projection bends, and the quay itself stays level.
  if(part==3) pos.y=-pos.y;
  float depth=1000.-position.z;
  float focal=1000./depth;
  vec2 p=vec2((position.x-camera.x)*focal + camera.x*.69,
              (165.+camera.y-pos.y)*focal-165.-camera.y*.69);
  if(part==0) {
    p=vec2(.5,view.z)+p/vec2(1236.,840.);
  } else {
    // An off-centre projection keeps verticals upright on wide panes.
    p=vec2(view.w,view.z)+(p+vec2(188.*(focal-1.),0.))*view.xy;
  }
  screenY=p.y;
  gl_Position=vec4((p.x*2.-1.)*depth,((1.-p.y)/.29-1.)*depth,
                   depth*1.05-390.,depth);
}`;

const valleyFragment = `#version 300 es
precision highp float;
precision highp int;
in vec4 pigment;
in vec3 pos;
in vec3 sunUV;
in float screenY;
uniform int part;
uniform int mode;
uniform float clockTime;
uniform highp sampler2DShadow shade;
out vec4 outColor;
float noise(vec2 p) {
  vec3 v=fract(p.xyx*vec3(.1031,.11369,.13787));
  v+=dot(v,v.yzx+19.19);
  return fract((v.x+v.y)*v.z);
}
float shadow(float lambert) {
  if(lambert<=0. || any(greaterThan(abs(sunUV-.5),vec3(.498)))) return 1.;
  float z=sunUV.z-.00065-.0014*(1.-lambert);
  vec2 o=vec2(.00064,0.);
  return .25*(texture(shade,vec3(sunUV.xy+o.xy,z))+
              texture(shade,vec3(sunUV.xy-o.xy,z))+
              texture(shade,vec3(sunUV.xy+o.yx,z))+
              texture(shade,vec3(sunUV.xy-o.yx,z)));
}
void main() {
  bool day=mode==2, sea=mode==1, stone=part==1;
  if(part==3) {
    float h=max(0.,screenY-.68);
    float wave=sin(gl_FragCoord.y*2.75+clockTime*2.7)+.5*sin(gl_FragCoord.y*1.18-clockTime*4.2);
    float alpha=clamp(.23+.20*wave,0.,.42)*exp(-h*20.);
    if(screenY<.68 || alpha<.015) discard;
    outColor=vec4(mix(pigment.rgb*vec3(.44,.62,.76),pigment.rgb,pigment.a)*alpha,alpha);
    return;
  }
  vec3 n=normalize(cross(dFdx(pos),dFdy(pos)));
  vec3 key=normalize(vec3(-.86,.68,.34));
  float direct=max(0., dot(n,key));
  float visible=stone?shadow(direct):1.;
  float fill=clamp(.5+.49*n.y,0.,1.);
  vec3 ambient=day?vec3(.5,.58,.73):vec3(.18,.26,.46);
  vec3 sun=day?vec3(.67,.57,.39):vec3(.63,.72,.81);
  vec3 base=pigment.rgb;
  vec3 light=ambient*(.74+.40*fill)+direct*sun*visible;
  vec3 c=base*light;
  vec3 fog=day?vec3(.866,.906,.976):(sea?vec3(.41,.552,.745):vec3(.55,.658,.968));

  float distanceFog=clamp(1.-exp(min(0.,pos.z)*.0008),0.,1.);
  if(!stone) {
    float altitude=clamp(-pigment.a,0.,1.);
    float crest=sin(.018*pos.x+.0006*pos.z+clockTime*.088);
    float bank=sin(.007*pos.x-.0019*pos.z-clockTime*.061);
    float air=smoothstep(.06,.92,altitude);
    vec3 haze=day?vec3(.91,.936,.98):sea?vec3(.57,.67,.80):vec3(.56,.651,.894);
    float scatter=.83*distanceFog+.067+.048*bank;
    vec3 shadeColor=day?vec3(.29,.392,.54):(sea?vec3(.048,.12,.23):vec3(.027,.047,.123));
    float back=clamp(1.-pos.z*.0015,0.,1.);
    if(pigment.a<0.) {
      vec3 granite=base*(.12+.13*direct+.05*fill);
      c=mix(shadeColor,granite,day?.36:.52);
      c+=.009*crest+.005*bank;
      c=mix(c,haze,clamp(scatter,0.,.90));
      float pool=clamp(air*.45+.10*exp(-pow(abs(altitude-.56+.13*bank)*4.,2.)),0.,1.);
      c=mix(c,haze,pool*(.14+.69*back));
      if(!day) c*=1.-.49*smoothstep(.684,.95,screenY);
    } else {
      c=mix(c,haze,distanceFog*.73+.07);
    }
    if(sea && screenY>.68) discard;
  } else {
    float foot=1.-smoothstep(-112.,6.,pos.y);
    float grain=noise(floor(pos.xy*1.8+pos.z*.4));
    c*=.963+.065*grain;
    if(pos.y < -1.) c=mix(c,base*.48,.52);
    c=mix(c,fog,day?.082:.095);
    c=mix(c,day?vec3(.6,.7,.87):vec3(.086,.13,.256),.69*foot);
    if(!sea) c+=vec3(.025,.036,.048)*smoothstep(65.,165.,pos.y);
  }
  float veil=.009*sin(pos.x*.014+clockTime*.1)+.013*sin(pos.x*.006+clockTime*.14);
  float low=exp(-pow(abs(screenY-(day?.866:.787)+veil)*14.,2.));
  if(day) {
    c=mix(c,vec3(.98,.97,.94),min(.96,.52*low+smoothstep(.805,1.025,screenY)*.95));
  } else if(!sea) {
    c+=vec3(.06,.081,.151)*low*(stone?.39:1.);
    c=mix(c,vec3(.029,.033,.105),smoothstep(.79,1.,screenY)*.89);
  }
  float radiance=(.91+.085*sin(clockTime*1.5+.72*floor(pos.x)))*max(0.,pigment.a);
  c=mix(c,base,radiance);
  // Mild highlight roll-off, plus stable output dither in the mist.
  c-=max(vec3(0.),c-.91)*.35;
  c+=(noise(gl_FragCoord.xy)-.5)*.011;
  outColor=vec4(c,1.);
}`;

function createValley(root, mode, repaint) {
  if (typeof WebGL2RenderingContext === "undefined") return null;
  const canvas = document.createElement("canvas");
  const gl = canvas.getContext("webgl2", {
    alpha: true, depth: true, antialias: true, powerPreference: "low-power",
  });
  if (!gl) return null;
  canvas.setAttribute("aria-hidden", "true");
  canvas.style.cssText = "position:absolute;left:0;bottom:0;width:100%;height:58%;pointer-events:none";
  let disposed = false, ready = false, program, shadow, locations, batches;
  const resources = [];
  function own(resource, cleanup) {
    resources.push(() => cleanup.call(gl, resource));
    return resource;
  }
  function compile(type, source) {
    const shader = own(gl.createShader(type), gl.deleteShader);
    gl.shaderSource(shader, source);
    gl.compileShader(shader);
    if (!gl.getShaderParameter(shader,gl.COMPILE_STATUS)) throw Error(gl.getShaderInfoLog(shader));
    return shader;
  }
  function link(fragment) {
    const p = own(gl.createProgram(), gl.deleteProgram);
    gl.attachShader(p, compile(gl.VERTEX_SHADER, valleyVertex));
    gl.attachShader(p, compile(gl.FRAGMENT_SHADER, fragment));
    gl.linkProgram(p);
    if (!gl.getProgramParameter(p, gl.LINK_STATUS)) throw Error(gl.getProgramInfoLog(p));
    return p;
  }
  function upload(data) {
    const vao = own(gl.createVertexArray(), gl.deleteVertexArray);
    gl.bindVertexArray(vao);
    gl.bindBuffer(gl.ARRAY_BUFFER, own(gl.createBuffer(), gl.deleteBuffer));
    gl.bufferData(gl.ARRAY_BUFFER, data, gl.STATIC_DRAW);
    gl.vertexAttribPointer(0,3,gl.FLOAT,false,28,0);
    gl.vertexAttribPointer(1,4,gl.FLOAT,false,28,12);
    gl.enableVertexAttribArray(0);
    gl.enableVertexAttribArray(1);
    return () => {
      gl.bindVertexArray(vao);
      gl.drawArrays(gl.TRIANGLES,0,data.length / 7);
    };
  }
  function prepare() {
    const model = valleyModels.get(mode) || valleyGeometry(mode);
    valleyModels.set(mode,model);
    batches = [upload(model.land),upload(model.town)];
    gl.enable(gl.DEPTH_TEST);
    gl.depthFunc(gl.LEQUAL);
    shadow = own(gl.createTexture(),gl.deleteTexture);
    gl.bindTexture(gl.TEXTURE_2D,shadow);
    gl.texStorage2D(gl.TEXTURE_2D,1,gl.DEPTH_COMPONENT24,1024,1024);
    for (const [param,value] of [
      [gl.TEXTURE_MIN_FILTER,gl.LINEAR], [gl.TEXTURE_MAG_FILTER,gl.LINEAR],
      [gl.TEXTURE_WRAP_S,gl.CLAMP_TO_EDGE], [gl.TEXTURE_WRAP_T,gl.CLAMP_TO_EDGE],
      [gl.TEXTURE_COMPARE_MODE,gl.COMPARE_REF_TO_TEXTURE], [gl.TEXTURE_COMPARE_FUNC,gl.LEQUAL],
    ]) gl.texParameteri(gl.TEXTURE_2D,param,value);
    const depth = own(gl.createFramebuffer(),gl.deleteFramebuffer);
    gl.bindFramebuffer(gl.FRAMEBUFFER,depth);
    gl.framebufferTexture2D(gl.FRAMEBUFFER,gl.DEPTH_ATTACHMENT,gl.TEXTURE_2D,shadow,0);
    gl.drawBuffers([gl.NONE]);
    gl.readBuffer(gl.NONE);
    if (gl.checkFramebufferStatus(gl.FRAMEBUFFER) !== gl.FRAMEBUFFER_COMPLETE) throw Error("Depth buffer unavailable");
    const pass = link("#version 300 es\nprecision highp float; void main() {}");
    gl.useProgram(pass);
    gl.uniform1i(gl.getUniformLocation(pass,"part"),2);
    gl.viewport(0,0,1024,1024);
    gl.clear(gl.DEPTH_BUFFER_BIT);
    batches[1]();
    gl.bindFramebuffer(gl.FRAMEBUFFER,null);
    program = link(valleyFragment);
    gl.useProgram(program);
    locations = Object.fromEntries(["view","camera","part","clockTime"].map(
      name => [name,gl.getUniformLocation(program,name)]));
    gl.uniform1i(gl.getUniformLocation(program,"mode"),mode);
    gl.uniform1i(gl.getUniformLocation(program,"shade"),0);
    canvas.dataset.omhValley = String((model.town.length + model.land.length) / 21);
    ready = true;
  }
  function paint(t, w, h, dpr) {
    if (!ready || !w || !h) return;
    const scale = Math.min(dpr,Math.sqrt(1530000 / (w*h*.58)));
    const width = Math.round(w*scale), height = Math.round(h*.58*scale);
    if (canvas.width !== width || canvas.height !== height) {
      canvas.width = width; canvas.height = height;
    }
    gl.viewport(0,0,width,height);
    gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT);
    const unit = Math.min(w/1170,h/840);
    const coast = mode === 1;
    gl.uniform4f(locations.view,unit/w,unit/h,coast ? .68 : mode === 2 ? .79 : .81, coast ? .83 : .79);
    // Independent, slow dolly. Nearby rocks cross the frame faster than the
    // skyline and the vanishing point never snaps to an input event.
    gl.uniform2f(locations.camera, 28*Math.sin(t*.175), 3.5*Math.sin(.25*t));
    gl.uniform1f(locations.clockTime,t);
    if (coast) {
      gl.enable(gl.BLEND);
      gl.blendFunc(gl.ONE,gl.ONE_MINUS_SRC_ALPHA);
      gl.uniform1i(locations.part,3);
      batches[1]();
      gl.disable(gl.BLEND);
      gl.clear(gl.DEPTH_BUFFER_BIT);
    }
    for (let i=0;i<2;i++) {
      gl.uniform1i(locations.part,i);
      batches[i]();
    }
  }
  function lost(event) {
    event.preventDefault();
    ready = false;
    resources.length = 0;
    canvas.style.visibility = "hidden";
    repaint();
  }
  function restore() {
    if (disposed) return;
    try {
      prepare();
      canvas.style.visibility = "";
    } catch (error) { console.warn("Celestials valley unavailable", error); }
    repaint();
  }
  function destroy() {
    disposed = true;
    ready = false;
    canvas.removeEventListener("webglcontextlost",lost);
    canvas.removeEventListener("webglcontextrestored",restore);
    for (const release of resources.splice(0)) release();
    canvas.remove();
    gl.getExtension("WEBGL_lose_context")?.loseContext();
  }
  try { prepare(); } catch (error) {
    console.warn("Celestials valley unavailable", error);
    destroy();
    return null;
  }
  canvas.addEventListener("webglcontextlost",lost);
  canvas.addEventListener("webglcontextrestored",restore);
  root.appendChild(canvas);
  return { paint, destroy, get ready() { return ready; } };
}
