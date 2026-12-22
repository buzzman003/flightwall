"""GLSL 1.20 for the full-resolution illustrated flight window only.

Local space in metres is east/up/south. Ray directions and the physical
model share the same camera. The sky, sun, cloud banks and street lights
are illustrations, never interpolated aircraft telemetry.
"""

# Cloud tops are not in a METAR. These are drawing parameters only, in
# metres relative to the field like the scene camera. Never put generated
# values into a scene or its HUD.
_COVER = {"FEW": .19, "SCT": .43, "BKN": .76, "OVC": 1.}
_EMPTY = (0., 0., 0., 0.)


def sky_uniforms(scene):
    """Bound the cost of several decks to one bank of 15 ray samples."""
    weather = scene.get("weather")
    effects = scene.get("surface_effects")
    if effects is None:  # Older illustrated previews use only a condition.
        effects = {weather: 1.}
    storm = effects.get("storm", 0.)
    result = dict(rain=(effects.get("rain", 0.),), snow=(effects.get("snow", 0.),),
                  fog=(effects.get("fog", effects.get("mist", 0.)),), storm=(storm,),
                  deck0=_EMPTY, deck1=_EMPTY, deck2=_EMPTY)
    if weather == "clear":
        return result
    bases = {}
    for cover, feet in scene.get("cloud_layers", ()):
        meters = feet * .3048
        bases[meters] = max(bases.get(meters, 0.), _COVER[cover])
    if not bases:
        # Atmospheric backdrop when telemetry is absent. Neither a weather
        # report nor a forecast. Never invent precipitation for it.
        amount = {"clouds": .68, "rain": .89, "storm": 1., "fog": .8,
                  "mist": .45, "snow": .91}.get(weather, .32)
        result["deck0"] = (540., 7360., amount, 15.) if storm else (1800., 3050., amount, 15.)
        return result
    layers = sorted(bases.items())
    if len(layers) > 3:
        # Keep low detail on descent and the dominant layer overhead.
        layers = layers[:2] + [max(layers[2:], key=lambda pair: pair[1])]
    for i, (base, amount) in enumerate(layers):
        depth = 320. + amount * 1260. + storm * 4200.
        if i + 1 < len(layers):
            depth = min(depth, .87 * (layers[i+1][0] - base))
        result["deck" + str(i)] = (base, depth, amount, float(15 // len(layers)))
    return result


QUAD = """
#version 120
varying vec2 uv;
void main() {
    gl_Position=gl_Vertex;
    uv=gl_Vertex.xy*.5+.5;
}
"""

SKY = """
#version 120
varying vec2 uv;
uniform vec3 eye, rightV, upV, lookV, sun;
uniform vec2 fov, center, degreesM;
uniform vec4 tile;
uniform sampler2D relief, grain, surface, ridges;
uniform vec3 ridgeBand;
uniform vec4 bounds;
uniform vec2 along;
uniform float parked, paving, bridgeAngle;
uniform vec2 tug;
uniform float altitude, second, brightness, rain, snow, storm, fog, airfield, rollout, mappedSurface;
uniform vec4 deck0, deck1, deck2;
uniform vec2 drift;
uniform vec4 strip0, strip1, strip2, strip3, strip4, strip5, strip6, strip7;
float n(vec2 p) {
    return texture2D(grain,(p+.5)/256.).x;
}
float vnoise(vec3 p) {
    vec3 a=floor(p), b=fract(p);
    b=b*b*(3.-2.*b);
    vec2 f=texture2D(grain,(a.xz+vec2(37.,17.)*a.y+b.xz+.5)/256.).rg;
    return mix(f.r,f.g,b.y);
}
float bank(vec3 p) {
    float f=.53*vnoise(p);
    f+=.27*vnoise(p*2.08);
    f+=.135*vnoise(p*4.26);
    f+=.065*vnoise(p*8.68);
    return f;
}
float hash(vec2 p) {
    return fract(sin(dot(p,vec2(112.73,47.21)))*19735.31);
}
vec3 skyColor(vec3 rd, float day, float gold) {
    float h=clamp(rd.y+.012,0.,1.);
    float s=clamp(dot(rd,sun),0.,1.);
    float a=pow(s,12.);
    vec3 night=mix(vec3(.065,.123,.229),vec3(.006,.015,.047),smoothstep(0.,.5,h));
    vec2 st=rd.xz/max(.12,h+.1)*300.;
    night+=.74*smoothstep(.995,1.,hash(floor(st)))*(1.-smoothstep(.0,.33,length(fract(st)-.5)))*smoothstep(.08,.28,h);
    vec3 noon=mix(vec3(.68,.843,.963),vec3(.044,.29,.61),pow(h,.45));
    // Solar altitude anchors the civil interval at -6 to about -.83
    // degrees (aa.usno.navy.mil/faq/RST_defs). East is +X. Give dawn
    // a cooler rose palette and dusk a deeper amber facing the sun.
    float civil=smoothstep(-.104528,-.01454,sun.y);
    float east=smoothstep(-.38,.38,sun.x);
    float toward=smoothstep(-.28,.92,dot(rd.xz,sun.xz));
    vec3 ember=mix(vec3(1.,.45,.184),vec3(1.,.634,.52),east);
    vec3 horizon=mix(vec3(.653,.427,.583),ember,toward);
    vec3 dusk=mix(horizon,vec3(.137,.175,.399),smoothstep(0.,.38,h));
    dusk=mix(dusk,vec3(.06,.087,.23),smoothstep(.32,.88,h));
    float blueHour=smoothstep(-.19,-.104528,sun.y)*(1.-civil);
    vec3 col=mix(night,mix(noon,dusk,gold),day);
    col+=blueHour*(vec3(.052,.106,.248)*(1.-h)+ember*toward*exp(-h*18.)*.38);
    col+=vec3(1.,.73,.41)*(.24*a+.4*pow(s,75.)+.54*pow(s,720.))*day;
    col+=vec3(1.,.96,.79)*smoothstep(.99993,.99998,s)*civil;
    float wisps=n(rd.xz/max(.045,h)*vec2(3.,8.))*.65+.35*n(rd.xz/max(.045,h)*vec2(8.,26.));
    col+=smoothstep(.57,.92,wisps)*.105*smoothstep(0.,.17,h)*day*step(.01,deck0.z);
    return col;
}
vec3 runway(vec3 base, vec2 p, vec4 ends, float width, float night) {
    vec2 segment=ends.zw-ends.xy;
    float len=length(segment);
    if(len<10.)return base;
    vec2 d=segment/len;
    vec2 k=vec2(abs(dot(p-ends.xy,vec2(-d.y,d.x))),dot(p-ends.xy,d));
    float tip=min(k.y,len-k.y);
    if(tip < -30. || k.x>95.)return base;
    float wt=max(.25,width);
    float edge=1.-smoothstep(23.-wt,23.+wt,k.x);
    vec3 asphalt=vec3(.115,.13,.15)*mix(1.,.28,night);
    float paint=1.-smoothstep(.1,1.+wt, min(abs(k.x-20.), k.x+step(.56,fract(k.y/60.))*4.));
    float threshold=step(tip,48.)*step(8.,tip)*step(.37,fract(k.x*.29));
    // Paired touchdown-zone blocks and a longer aiming mark leave a
    // distinct, stable white pattern after the yellow taxi lead-ins.
    float blocks=step(5.6,k.x)*step(k.x,11.2)*step(300.,tip)*step(tip,343.);
    float bars=step(8.,k.x)*step(k.x,10.)*step(144.,tip)*step(tip,912.)
               *step(mod(tip+6.,150.),23.);
    asphalt+=mix(.66,.18,night)*max(max(paint,threshold),max(blocks,bars));
    base=mix(base,asphalt,edge*smoothstep(-wt,wt,tip));
    float lights=length(vec2(k.x-25.,mod(k.y+23.,46.)-23.));
    base+=vec3(1.,.81,.59)*night*exp(-.27*lights)*1.7;
    base+=vec3(.2,1.,.69)*night*exp(-.3*abs(tip));
    return base;
}
// Repeating artwork in aircraft-local metres. It moves independently of
// all mapped data. It never extends into an inferred route on the diagram.
vec3 apron(vec2 q, vec3 light, float dist, float night) {
    vec2 p = q + vec2(0.,paving);
    vec2 seams = abs(mod(p+vec2(3.,3.),6.)-3.);
    float aa = clamp(dist*.00045,.02,.33);
    float joint = 1.-smoothstep(.012,.035+aa,min(seams.x,seams.y));
    float slab = n(floor((p+3.)/6.))*.085 + n(p*.31)*.029 + n(p*1.73)*.035;
    vec3 base = vec3(.363,.388,.412)*(.84+slab-.23*joint);
    vec3 yellow = vec3(.99,.67,.085);
    float x = abs(q.x);
    float line = x;
    if (parked>.5) {
        // Stand box, stop line, service lane and striped safety buffer.
        float box = max(x-20.,abs(q.y)-23.5);
        float band = step(-1.7,box)*step(box,0.)*step(.57,fract((q.x+.76*q.y)*.83));
        float paint = max(band,1.-smoothstep(.07,.13+aa,abs(box)));
        base = mix(base,vec3(.89,.25,.10),paint*.74);
        float road = abs(q.x-tug.x);
        base *= 1.-.28*(1.-smoothstep(3.25,3.40,road));
        base += .41*(1.-smoothstep(.03,.09+aa,abs(road-3.31)));
        line = min(max(line,q.y-16.),max(abs(q.y-16.),x-1.7));
    } else {
        line = min(line,abs(abs(x-14.)-.21));
        base *= .87+.13*smoothstep(.2,4.,abs(x-2.9));
    }
    base *= .65+.35*smoothstep(.17,.26+aa,line);
    base = mix(base,yellow,1.-smoothstep(.054,.105+aa,line));
    vec3 result = base*(light+night*vec3(.17,.203,.23));
    if (parked>.5) {
        float under = max(abs(q.x-tug.x)-1.,abs(q.y+tug.y+3.9)-5.);
        float bridge = max(abs(q.x+7.+(42.-q.y)*tan(bridgeAngle))-1.8,16.-q.y);
        result *= .46+.54*smoothstep(0.,1.8,min(under,bridge));
    } else {
        vec2 lamp=vec2(x-16.,mod(p.y+15.,30.)-15.);
        result+=vec3(.025,.43,1.)*exp(-1.54*length(lamp))*(.8+1.7*night);
        vec2 guides=vec2(x,mod(p.y+6.,12.)-6.);
        result+=vec3(.025,1.,.69)*exp(-3.*length(guides))*night;
    }
    return result;
}
vec3 ground(vec3 ray, float dist, float day, float gold, float shine) {
    vec2 p=eye.xz+dist*ray.xz+drift;
    vec2 ll=center+p*degreesM;
    vec2 coord=(ll-tile.xy)*tile.zw;
    vec3 map=texture2D(relief,coord).rgb;
    float water=smoothstep(.012,.109,map.b-map.r)*smoothstep(-.01,.09,map.b-map.g);
    float fine=n(p*.0142)*.27+n(p*.0028)*.39+n(p*.00056)*.34;
    float tree=n(p*.082)*.3+n(p*.036)*.34+n(p*.016)*.36;
    float thicket=smoothstep(.33,.62,tree);
    vec3 land=pow(max(vec3(0.),map*1.32-.44),vec3(1.36))*vec3(.68,.82,.63);
    land*=.4+.74*fine+.3*tree;
    land=mix(land,land*vec3(.44,.758,.44),thicket*.85);
    vec2 grid=mat2(.966,.259,-.259,.966)*p*.009;
    grid+=2.6*vec2(n(p*.00028),n(p*.00047));
    vec2 lots=fract(grid*vec2(3.,5.))-.5;
    float plot=n(floor(grid*vec2(3.,5.)));
    float roof=(1.-smoothstep(.28,.36,max(abs(lots.x),abs(lots.y))))*step(.37,plot);
    float block=n(floor(grid));
    vec2 lane=abs(fract(grid)-.5);
    float roads=smoothstep(.466,.498,max(lane.x,lane.y));
    float city=max(smoothstep(.32,.74,n(p*.00037)),airfield*.58)*smoothstep(.22,.55,n(floor(grid)*.33));
    float night=1.-day*.94;
    float lit=smoothstep(.50,.90,block);
    float wide=smoothstep(.48,.50,abs(fract(grid.x*.136+sin(grid.y*.063)*.62)-.5));
    float lamp=exp(-85.*dot(lots,lots))*step(.77,plot);
    vec3 lights=vec3(1.,.57,.23)*(.84*lit*roads+.86*wide+.14*lit+lamp*2.5)*city;
    lights+=vec3(.57,.81,1.)*smoothstep(.87,.985,n(p*.022))*city;
    land=mix(land,vec3(.42,.422,.411)*(.62*block+.13+.75*plot),city*(.27+.62*roof));
    land+=.11*(roads+wide)*city;
    vec3 sea=mix(vec3(.012,.17,.279),vec3(.076,.642,.71),smoothstep(.43,.70,map.r));
    sea+=vec3(.03,.18,.13)*(fine-.37);
    vec3 groundLit=mix(vec3(.115,.137,.24),mix(vec3(1.,1.01,1.08),vec3(1.12,.666,.45),gold),day);
    vec3 base=mix(land,sea,water)*groundLit+night*lights*(1.-water);
    base+=vec3(1.,.87,.63)*shine*water*(.35+fine)*day;
    vec2 fieldUV=(ll-bounds.xy)*bounds.zw;
    vec2 nearEdge=min(fieldUV,1.-fieldUV);
    float local=smoothstep(.0,.105,min(nearEdge.x,nearEdge.y));
    if(local>0.){
        vec3 realLand=texture2D(surface,fieldUV).rgb;
        float wet=smoothstep(.03,.2,realLand.b-realLand.r);
        float pavement=smoothstep(.38,.66,realLand.r)*(1.-wet);
        vec3 detail=realLand*(.61+fine*.37+tree*.25)*groundLit;
        detail+=night*pavement*(vec3(.82,.49,.18)*(.09+lamp+roads*.8));
        detail+=wet*shine*day*vec3(.29,.23,.10);
        base=mix(base,detail,local);
    }
    if(rollout>.5 && mappedSurface<.5){
        // Neutral foreground under the grounded model, with only the
        // mapped runways painted over it. No guessed taxi centreline.
        vec3 asphalt=vec3(.24,.25,.27)*(.79+.25*fine+.15*tree)*groundLit;
        base=mix(asphalt,base,smoothstep(32.,135.,length(p)));
    }
    if(airfield>0.){
        float width=dist*.00036;
        base=runway(base,p,strip0,width,night);
        base=runway(base,p,strip1,width,night);
        base=runway(base,p,strip2,width,night);
        base=runway(base,p,strip3,width,night);
        base=runway(base,p,strip4,width,night);
        base=runway(base,p,strip5,width,night);
        base=runway(base,p,strip6,width,night);
        base=runway(base,p,strip7,width,night);
    }
    if(altitude<6.){
        vec2 q=vec2(dot(p,vec2(-along.y,along.x)),dot(p,along));
        if(rollout<.5 && mappedSurface<.5){
            float d=length(q);
            if (d<260.) base=mix(apron(q,groundLit,dist,night),base,smoothstep(55.,260.,d));
        }
        float fuselage=length(q*vec2(.35,.049));
        float wing=length(vec2(q.x*.055,(q.y+abs(q.x)*.43-.7)*.25));
        base*=.45+.55*smoothstep(.56,1.24,min(fuselage,wing));
    }
    return base;
}
void clouds(inout vec4 sum, vec4 deck, vec3 rd, vec3 start, float day, float gold, float groundDist) {
    if(deck.w<1. || sum.a>.987)return;
    float bottom=deck.x, top=bottom+deck.y;
    float dy=rd.y<0.?min(rd.y,-.0001):max(rd.y,.0001);
    float a=(bottom-start.y)/dy, b=(top-start.y)/dy;
    float d0=max(0.,min(a,b)), d1=min(min(max(a,b),groundDist),78000.);
    if(d1<=d0)return;
    float dt=(min(d1,d0+14600.)-d0)/deck.w;
    float d=d0+dt*(.32+.07*hash(floor(gl_FragCoord.xy)));
    float sunlit=pow(max(0.,dot(sun,rd)),7.);
    vec3 shadow=mix(vec3(.036,.064,.13),mix(vec3(.352,.482,.661),vec3(.405,.289,.396),gold),day);
    vec3 rim=mix(vec3(.16,.224,.327),mix(vec3(.99,1.,1.),vec3(1.,.766,.506),gold),day);
    rim+=day*sunlit*vec3(.24,.16,.08);
    for(int i=0;i<15;i++){
        if(float(i)>=deck.w)break;
        vec3 q=start+rd*d;
        float h=clamp((q.y-bottom)/max(.1,deck.y),0.,1.);
        vec3 m=q*(.00046+max(.0,1.-deck.y/1900.)*.00067);
        m.x+=second*.007+bottom*.0011;
        m.y*=1.62;
        float shape=smoothstep(0.,.18,h)*(1.-smoothstep(.38,1.,h));
        float value=.61*bank(m)+.39*vnoise(m*.34);
        float den=clamp((value-.815+deck.z*.38+shape*.19)*4.,0.,1.)*shape;
        den=max(den,step(.995,deck.z)*shape*.67);
        if(den>.003){
            float shade=clamp(.39+.64*h+(value-vnoise(m+sun*.18))*1.5-den*.27,.0,1.);
            vec3 cc=mix(shadow,rim,shade)*(1.-storm*.31);
            cc+=vec3(1.,.795,.555)*day*pow(shade,3.)*.19;
            float amount=min(.90,den*dt*max(.00176,5.7/max(1.,deck.y)))*(1.-smoothstep(44000.,78000.,d));
            sum+=vec4(cc,1.)*amount*(1.-sum.a);
        }
        if(sum.a>.987)break;
        d+=dt;
    }
}
float flurries(vec2 p, float speed) {
    // Per-column drift, two depths. No per-particle CPU updates.
    p.y+=second*speed;
    vec2 id=floor(p);
    float seed=n(id);
    vec2 flake=vec2(.5+.29*sin(second*1.8+seed*68.),.2+.6*fract(seed*23.));
    return smoothstep(.58,.93,seed)*(1.-smoothstep(.012,.106,distance(fract(p),flake)));
}
vec3 mountains(vec3 sky, vec3 ray, float height, float day, float gold, inout float dist) {
    // Only sample the narrow sky strip above the curved ground. Bearing
    // starts at north (-Z) and wraps through east (+X). Texture channels
    // carry slopes for four successively more distant terrain bands.
    if(ridgeBand.z<=0. || height>=1500. || ray.y>.154)return sky;
    vec2 at=vec2(atan(ray.x,-ray.z)/6.2831853,ridgeBand.x+height*ridgeBand.y);
    vec4 slope=texture2D(ridges,at)*.153;
    float rise=ray.y/length(ray.xz);
    if(max(max(slope.r,slope.g),max(slope.b,slope.a))<=max(0.,rise-.00065))return sky;
    vec4 masks=smoothstep(vec4(rise-.00065),vec4(rise+.00065),slope)
              *smoothstep(vec4(0.),vec4(.002),slope);
    float strength=ridgeBand.z*(1.-smoothstep(800.,1500.,height));
    float heat=gold*(.25+.75*max(0.,dot(ray,sun)));
    vec3 crest=mix(vec3(.225,.331,.423),vec3(.39,.23,.29),heat);
    vec3 hills=mix(vec3(.023,.044,.079),crest,day);
    // Adjacent bearings give each band a lit and a shaded side. Keep
    // the detail periodic at the wrap as the camera turns through north.
    vec2 dx=vec2(1./1024.,0.);
    vec4 grade=(texture2D(ridges,at-dx)-texture2D(ridges,at+dx))*12.47;
    vec4 facets=1.+clamp(grade,-1.,1.)*dot(sun.xz,vec2(-ray.z,ray.x))*day*.34;
    float detail=n(vec2(at.x*4608.,rise*320.))-.5;
    hills*=1.+.14*detail;
    vec3 col=mix(sky,hills*facets.a,.53*masks.a);
    col=mix(col,hills*facets.b,.60*masks.b);
    col=mix(col,hills*.80*facets.g,.78*masks.g);
    col=mix(col,hills*.54*facets.r,.88*masks.r);
    // Keep the clouds beyond the ridgeline behind it. Fog and falling
    // precipitation are still composited in front of the mountains.
    dist=mix(dist,82000.,masks.a*strength);
    dist=mix(dist,49000.,masks.b*strength);
    dist=mix(dist,24000.,masks.g*strength);
    dist=mix(dist,8500.,masks.r*strength);
    return mix(sky,col,strength);
}
void main(){
    vec2 q=(uv*2.-1.)*fov;
    vec3 ray=normalize(lookV+rightV*q.x+upV*q.y);
    float day=smoothstep(-.14,.067,sun.y);
    float gold=1.-smoothstep(.005,.33,abs(sun.y));
    vec3 col=skyColor(ray,day,gold);
    vec3 start=vec3(eye.x+drift.x,max(.85,altitude+eye.y),eye.z+drift.y);
    float dist=1000000.;
    float earth=ray.y*ray.y-start.y/3185500.;
    if(earth>0. && ray.y<0.){
        dist=2.*start.y/(-ray.y+sqrt(earth));
        float shine=pow(max(dot(reflect(ray,vec3(0.,1.,0.)),sun),0.),34.);
        vec3 land=ground(ray,dist,day,gold,shine);
        float haze=1.-exp(-dist*(.000011+.000039*rain+.000061*snow));
        col=mix(land,col,haze);
    }else{
        col=mountains(col,ray,start.y,day,gold,dist);
    }
    vec3 grey=vec3(.52,.58,.66)*(.14+.86*day);
    col=mix(col,grey,clamp(.56*rain+.44*snow,0.,.76));
    vec4 cl=vec4(0.);
    // March front to back both above and below the cloud bases. Empty
    // or occluded decks cost no noise samples.
    clouds(cl,ray.y<0.?deck2:deck0,ray,start,day,gold,dist);
    clouds(cl,deck1,ray,start,day,gold,dist);
    clouds(cl,ray.y<0.?deck0:deck2,ray,start,day,gold,dist);
    col=col*(1.-cl.a)+cl.rgb;
    if(fog>0.){
        // Integrate a thin bank hugging the field. Looking down through
        // fog is different from looking along it or up out of it.
        float path=min(dist,14000.);
        float endHeight=max(.0,start.y+path*ray.y);
        float delta=endHeight-start.y;
        float layer=exp(-start.y/109.);
        if(abs(delta)>.01)layer=109.*(layer-exp(-endHeight/109.))/delta;
        float veil=1.-exp(-fog*.00185*path*layer);
        col=mix(col,grey*(1.04+.11*n(ray.xz*7.+second*.018)),veil);
    }
    // Keep falling precipitation vertical in world space as the
    // camera rolls. The weather belongs to the field, never cruise.
    vec2 fall=mat2(upV.y,rightV.y,-rightV.y,upV.y)*q;
    if(rain>.0){
        vec2 rainUV=fall*vec2(450.,32.);
        rainUV.x+=59.*fall.y;
        rainUV.y+=second*17.;
        col+=.20*rain*step(.964,n(floor(rainUV)))*smoothstep(.0,.88,fract(rainUV.y));
    }
    if(snow>.0){
        float flakes=.52*flurries(fall*77.,4.8)+flurries(fall*34.+31.,6.2);
        col=mix(col,vec3(.91,.96,1.),min(.92,snow*flakes));
    }
    col*=1.02-.21*dot(uv-.5,uv-.5);
    // A single soft, distant illumination in a reported thunderstorm.
    if(storm>.5){
        float t=mod(second,20.)-5.8;
        float glow=exp(-abs(t)*5.)*smoothstep(-.24,.18,ray.y);
        col+=vec3(.29,.32,.45)*glow;
    }
    gl_FragColor=vec4(col*brightness,1.);
}
"""

PLANE_VS = """
#version 120
varying vec3 normal, albedo, toEye;
varying float localZ;
uniform vec3 eye, rightV, upV, lookV, planeX, planeY, planeZ;
uniform vec3 localOffset;
uniform float bridgeAngle, cabin, spin;
uniform vec2 fov, lean;
void main(){
    mat3 orient=mat3(planeX,planeY,planeZ);
    vec3 pos=gl_Vertex.xyz, n=gl_Normal;
    if (spin!=0.) {
        float c=cos(spin), s=sin(spin);
        mat2 turn=mat2(c,s,-s,c);
        pos.xy=turn*pos.xy;
        n.xy=turn*n.xy;
    }
    if (lean.y!=0.) {
        float c=cos(lean.y), s=sin(lean.y);
        mat2 bank=mat2(c,s,-s,c);
        pos.yz=bank*pos.yz;
        n.yz=bank*n.yz;
    }
    if (lean.x!=0.) {
        float c=cos(lean.x), s=sin(lean.x);
        mat2 yaw=mat2(c,-s,s,c);
        pos.xz=yaw*pos.xz;
        n.xz=yaw*n.xz;
    }
    if (bridgeAngle>0.) {
        float c=cos(bridgeAngle), s=sin(bridgeAngle);
        mat2 pivot=mat2(c,s,-s,c);
        pos.xz=pivot*(pos.xz+vec2(7.,42.))-vec2(7.,42.);
        n.xz=pivot*n.xz;
    }
    vec3 p=orient*(pos+localOffset)-eye;
    localZ=gl_Vertex.z;
    normal=orient*n;
    toEye=-p;
    albedo=gl_Color.rgb;
    float z=dot(p,lookV);
    gl_Position=vec4(dot(p,rightV)/fov.x,dot(p,upV)/fov.y,1.002*z-(cabin>.5?.10:.801),z);
}
"""

PLANE_FS = """
#version 120
varying vec3 normal, albedo, toEye;
varying float localZ;
uniform vec3 sun;
uniform float brightness, emission, cabin;
void main(){
    vec3 N=normalize(normal), V=normalize(toEye);
    vec3 R=reflect(-V,N);
    float day=smoothstep(-.14,.067,sun.y);
    float gold=1.-smoothstep(.005,.33,abs(sun.y));
    vec3 key=mix(vec3(1.,.987,.927),vec3(1.12,.58,.325),gold);
    float diffuse=max(dot(sun,N),0.);
    vec3 fill=mix(vec3(.27,.335,.43),vec3(.56,.714,.911),N.y*.5+.5);
    float gloss=pow(max(0.,dot(normalize(V+sun),N)),82.);
    float edge=pow(1.-abs(dot(N,V)),3.);
    float moon=max(dot(N,normalize(vec3(.54,.85,-.21))),0.)*.46;
    vec3 lit=fill*(.60+.12*day)+key*day*diffuse*.54+vec3(.63,.77,1.)*moon*(1.-day);
    vec3 color=albedo*lit+day*key*gloss*.58;
    color+=vec3(.73,.85,1.)*edge*(.16+.21*day);
    color+=vec3(.14,.21,.31)*smoothstep(-.1,.5,R.y)*.21;
    if (day<.5 && abs(albedo.r-.047)<.005 && abs(albedo.g-.109)<.005)
        color+=vec3(.95,.64,.27)*smoothstep(-16.,-11.,localZ)*.60;
    if (cabin>.5) {
        color=albedo*(.73+.27*max(dot(N,normalize(vec3(.42,.77,-.45))),0.));
    }
    color+=albedo*emission;
    gl_FragColor=vec4(max(vec3(0.),color*brightness),1.);
}
"""
