/** Inline artwork so the banner stays sharp and works offline. */
export function DirectorArt() {
  return <svg aria-hidden="true" className="pointer-events-none absolute right-0 top-1/2 h-[115%] w-auto -translate-y-1/2" viewBox="0 0 580 240" fill="none">
    <defs>
      <linearGradient id="wave" x1="0" x2="1">
        <stop stopColor="#7744ff" stopOpacity="0"/><stop offset=".36" stopColor="#a687ff"/>
        <stop offset=".68" stopColor="#c4a0ff"/><stop offset="1" stopColor="#fb8eff"/>
      </linearGradient>
      <linearGradient id="glass" x1="0" y1="0" x2=".75" y2="1">
        <stop stopColor="#ffc9ff"/><stop offset=".22" stopColor="#c095ff"/><stop offset=".54" stopColor="#8052fb"/>
        <stop offset="1" stopColor="#4a22ad"/>
      </linearGradient>
      <linearGradient id="edge" x1=".2" y1="0" x2=".7" y2="1">
        <stop stopColor="#ffffff"/><stop offset=".44" stopColor="#e0caff"/><stop offset="1" stopColor="#946dff"/>
      </linearGradient>
      <linearGradient id="back" x1="0" x2="1" y1="0" y2="1">
        <stop stopColor="#8862ff"/><stop offset="1" stopColor="#462194" stopOpacity=".45"/>
      </linearGradient>
      <filter id="bloom" x="-100%" y="-100%" width="300%" height="300%"><feGaussianBlur stdDeviation="16"/></filter>
      <path id="spark" d="M0 -14 Q1 -1 12 0 Q1 1 0 14 Q-1 1 -12 0 Q-1 -1 0 -14" fill="#fff"/>
      <path id="play" d="M-15 -24 Q-15 -33 -7 -29 L28 -6 Q36 0 28 6 L-7 29 Q-15 33 -15 24Z"/>
    </defs>
    <ellipse cx="375" cy="120" rx="145" ry="78" fill="#7843ff" opacity=".45" filter="url(#bloom)"/>
    {Array.from({length: 22},(_,i)=><path key={i}
      d={`M0 ${130+i*3} C140 ${165-i*5} 220 ${-36+i*5} 364 ${96+i*3} S520 ${230-i*6} 610 ${52+i*4}`}
      stroke="url(#wave)" strokeWidth=".7" opacity={.16+i*.013}/>)}
    <g stroke="url(#wave)" strokeWidth="2.7" strokeLinecap="round" opacity=".85">
      <path d={Array.from({length: 112},(_,i)=>{
        const x = i*5.4;
        const h = 1+Math.pow(Math.sin(i*.62),2)*(9+32*Math.pow(Math.sin(i*.163),6))*(.6+.4*Math.cos(i*2.24));
        const y = 128+Math.sin(x/110)*7;
        return `M${x.toFixed(1)} ${(y-h).toFixed(2)}v${(2*h).toFixed(2)}`;
      }).join(" ")}/>
    </g>
    <g transform="translate(359 120) rotate(-12) skewY(3)">
      {[-2,-1,0].map(i=><g key={i} transform={`translate(${i*25} ${i*8})`} opacity={1+i*.18}>
        <rect x="-67" y="-60" width="141" height="132" rx="30" fill="#3a198f" stroke="#a780ff" strokeWidth="1.4"/>
        <rect x="-62" y="-64" width="141" height="131" rx="29" fill={i ? "url(#back)" : "url(#glass)"} stroke="url(#edge)" strokeWidth="1.5"/>
        <path d="M-54 29 V-35 Q-54 -56 -33 -56 H46 Q66 -56 71 -37 Q14 -51 -54 29" fill="white" opacity=".13"/>
      </g>)}
      <use href="#play" transform="translate(10 5)" fill="#432689" opacity=".6"/>
      <use href="#play" transform="translate(11 0)" fill="url(#edge)" stroke="white" strokeWidth="2"/>
    </g>
    <use href="#spark" transform="translate(228 59) scale(.65)"/>
    <use href="#spark" transform="translate(456 45)"/>
    <use href="#spark" transform="translate(469 61) scale(.42)"/>
    <use href="#spark" transform="translate(246 192) scale(.86)"/>
  </svg>;
}
