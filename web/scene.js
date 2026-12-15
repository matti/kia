// The terminal e-Soul, parked on a lakeshore at dusk.
function paintScene(canvas) {
  const c = canvas.getContext("2d");
  let seed = 59;
  function random() {
    seed = (seed * 16807) % 2147483647;
    return seed / 2147483647;
  }
  function rect(x,y,w,h,color) {
    c.fillStyle = color;
    c.fillRect(Math.floor(x),Math.floor(y),w,h);
  }
  function fade(y,end,colors) {
    const g = c.createLinearGradient(0,y,0,end);
    colors.forEach((v,i)=>g.addColorStop(i/(colors.length-1),v));
    rect(0,y,216,end-y,g);
  }
  function disk(x,y,r,color) {
    for(let i=-r;i<=r;i++){
      const half = Math.floor(Math.sqrt(r*r-i*i));
      rect(x-half,y+i,half*2+1,1,color);
    }
  }
  function ridge(points, color, floor) {
    for(let i=1;i<points.length;i++){
      const [x0,y0] = points[i-1], [x1,y1] = points[i];
      for(let x=x0;x<x1;x++){
        const y = Math.floor(y0+(y1-y0)*(x-x0)/(x1-x0)+random()*1.7);
        rect(x,y,1,floor-y,color);
      }
    }
  }
  function pine(x,y,h,color) {
    rect(x,y-h,1,h,color);
    for(let i=2;i<h;i++){
      const w = Math.floor((i%5)*.49+i*.13);
      rect(x-w,y-h+i,2*w+1,1,color);
    }
  }
  fade(0,51,["#10151f","#243256","#564c91","#c473a2","#ffaf78"]);
  for(let i=0;i<42;i++) rect(random()*216,random()*24+8,1,1,"#e1ddffaa");
  for(const [x,y] of [[37,21],[127,15],[194,28],[69,30]]){
    rect(x-1,y,3,1,"#ffd7fd99");rect(x,y-1,1,3,"#ffe5f9");
  }
  const glow = c.createRadialGradient(151,38,5,151,38,40);
  glow.addColorStop(0,"#ffb784cc");glow.addColorStop(1,"#ff658700");
  rect(0,0,216,60,glow);
  disk(151,39,14,"#ffdfa0");
  for(let i=0;i<5;i++) rect(134,37+3*i,34,1,"#fe9674");
  for(let i=0;i<34;i++) rect(random()*216,random()*13+28,2+Math.floor(random()*18),1,"#ffc5ad55");
  ridge([[0,40],[25,32],[44,40],[71,28],[79,33],[95,30],[128,44],[146,47],[169,39],[181,41],[206,29],[216,30]],"#675283",55);
  ridge([[0,33],[31,45],[55,38],[81,49],[112,43],[147,51],[174,47],[190,38],[216,41]],"#423d74",55);
  fade(54,73,["#e8939b","#795f94","#364877"]);
  for(let i=0;i<100;i++) rect(random()*216,54+random()*17,2+Math.floor(random()*13),1,"#b587bd66");
  for(let i=0;i<22;i++) rect(138+random()*20,54+random()*14,3+Math.floor(random()*10),1,"#ffc591bb");
  for(const side of [0,1]){
    for(let i=0;i<45;i++){
      const x = side?215-i:i;
      const h = Math.floor(random()*12+(45-i)*.32);
      pine(x,58,h,"#242b52");
    }
    for(let i=0;i<27;i++) pine(side?215-i:i,69,Math.floor(random()*18+(28-i)*.62),"#121c34");
  }
  for(const [x,h] of [[5,54],[18,39],[29,30],[203,43],[215,57],[187,26]]) pine(x,70,h,"#11192e");
  rect(0,69,216,3,"#171f35");
  rect(0,72,216,1,"#735c81");
  fade(73,96,["#2a2a46","#171e31","#10151f"]);
  for(let i=0;i<12;i++) rect(i*29-5,82,17,1,"#695578");
  for(let i=0;i<56;i++) rect(random()*216,74+random()*14,Math.floor(random()*6),1,"#91789344");
  rect(51,76,115,3,"#101426");rect(61,74,95,6,"#101426");

  // A higher resolution profile keeps the lights and wheel spokes legible.
  c.save();
  c.translate(51,34);
  const navy="#152338", steel="#557594", pale="#e1f4ff", white="#fffafa", blue="#9dbdd8";
  for(let y=0;y<38;y++) {
    const x = y<3?10-2*y:y<23?5:3;
    const end = y<2?71+y*5:y<17?76+Math.floor((y-1)*1.32):y<21?97+(y-17)*4:y<29?110:113;
    rect(x,y,end-x,1,navy);
    if(y>0 && y<35) rect(x+1,y,end-x-2,1,y<21?white:y<29?pale:blue);
  }
  rect(4,2,70,2,"#fdf4ee"); rect(9,4,64,1,"#86afc9");
  rect(7,5,69,13,navy);
  for(let y=0;y<13;y++) {
    const color=y<3?"#254466":y<10?"#366184":"#4a7896";
    rect(10,5+y,13,1,color);
    rect(27,5+y,20,1,color);
    rect(51,5+y,21,1,color);
    rect(76,5+y,2+Math.floor(y*1.25),1,navy);
    rect(75,5+y,1+Math.floor(y*1.18),1,"#4c7894");
    if(y<10){
      for(const x of [19,39,65]) rect(x-y,5+y,3,1,"#6a99af");
    }
  }
  rect(51,16,24,2,navy);rect(6,18,89,1,"#7497af");
  rect(7,19,88,1,"#d3e2ef");rect(4,4,3,17,"#d03962");rect(4,8,2,9,"#ff605e");
  rect(3,20,6,6,"#ef4661");rect(3,20,6,2,"#ff8877");
  rect(70,13,8,4,navy);rect(70,13,7,2,white);
  rect(9,22,92,1,white);
  for(const x of [30,55]) rect(x,22,6,1,steel);
  for(const x of [25,49,76]) rect(x,19,1,13,"#95b8cb");
  rect(96,20,12,2,"#44607e");rect(99,20,9,1,"#ffffce");
  rect(103,23,7,6,navy);rect(105,24,5,3,"#fff7b2");rect(105,24,5,1,white);
  rect(3,32,109,4,steel);rect(3,35,109,3,navy);rect(5,38,103,1,"#0a1427");
  rect(33,34,48,1,"#49f7d1");rect(3,31,5,1,"#ff6384");
  rect(106,33,5,1,"#e8faff");
  for(const x of [21,93]){
    disk(x,34,11,navy);disk(x,35,10,"#0d1629");disk(x,35,7,steel);disk(x,35,6,"#243354");
    for(let i=0;i<8;i++){
      const a=i*Math.PI/4;
      for(let j=2;j<=6;j++) rect(x+Math.round(Math.cos(a)*j),35+Math.round(Math.sin(a)*j),2,1,pale);
    }
    disk(x,35,2,"#a4b9d1");rect(x,35,1,1,navy);
  }
  c.restore();
}
paintScene(document.getElementById("scene"));
