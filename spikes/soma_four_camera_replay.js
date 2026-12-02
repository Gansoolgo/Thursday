function installPickReplay({arms, scene, draw}) {
  const status = el("replayStatus");
  const pickTarget = el("pickTarget");
  const noTarget = "집기 후보를 계산해 주세요.";
  const placement = {x:270,y:138,yaw:0,size:25,width:40};
  const layouts = {
    b:{x:259,y:147,yaw:0,cells:shapes.B[2],color:0x64aa43},
    soma_z:{x:270,y:138,yaw:0,cells:shapes.Z[2],color:0x24518a,edgeRest:true},
  };
  const shape = new THREE.Group();
  const cube = new THREE.BoxGeometry(.96, .96, .96);
  const green = new THREE.MeshStandardMaterial({color:0x64aa43});
  function setShape(layout) {
    shape.clear();
    shape.visible=Boolean(layout);
    if (!layout) return;
    green.color.setHex(layout.color);
    const [cx,cy]=center(layout.cells);
    const edgeRotation=new THREE.Quaternion();
    if (layout.edgeRest) {
      const s=Math.SQRT1_2;
      edgeRotation.setFromRotationMatrix(new THREE.Matrix4().makeBasis(
        new THREE.Vector3(0,-s,-s),
        new THREE.Vector3(1,0,0),
        new THREE.Vector3(0,-s,s),
      ));
    }
    for (const [x,y,z] of layout.cells) {
      const block=new THREE.Mesh(cube,green);
      block.position.set(x-cx,z+.5,-(y-cy));
      if (layout.edgeRest) {
        block.position.applyQuaternion(edgeRotation);
        block.quaternion.copy(edgeRotation);
      }
      shape.add(block);
    }
    if (layout.edgeRest) {
      const lowest=Math.min(...shape.children.map(block=>block.position.y))-.96*Math.SQRT1_2;
      for (const block of shape.children) block.position.y-=lowest;
    }
  }
  scene.add(shape);
  const contacts = new THREE.Group();
  const dotGeometry = new THREE.SphereGeometry(.004,12,8);
  const dotMaterial = new THREE.MeshBasicMaterial({color:0xffda68});
  contacts.add(new THREE.Mesh(dotGeometry,dotMaterial),new THREE.Mesh(dotGeometry,dotMaterial));
  scene.add(contacts);
  contacts.visible=false;
  let generation = 0;

  function placeBlock() {
    const fields=["x","y","yaw","size"];
    const values=["pieceX","pieceY","pieceYaw","pieceSize"].map(id=>el(id).valueAsNumber);
    if (!values.every(Number.isFinite) || values[3]<=0) return false;
    fields.forEach((field,i)=>{placement[field]=values[i];});
    shape.position.set(placement.x/1000,0,-placement.y/1000);
    shape.rotation.y=radians(placement.yaw);
    shape.scale.setScalar(placement.size/1000);
    return true;
  }
  setShape(layouts.soma_z);
  placeBlock();

  function setPose(arm, angles) {
    arm.rots.forEach((joint,i)=>{joint.rotation.z=q(i,angles[i]);});
    arm.obj.updateMatrixWorld(true);
  }
  function tip(arm) {
    return arm.rots[4].children[0].localToWorld(new THREE.Vector3(.005,0,-.085));
  }
  function quality(arm, wanted, yaw) {
    const rotation = arm.rots[4].children[0].getWorldQuaternion(new THREE.Quaternion());
    const down = new THREE.Vector3(0,0,-1).applyQuaternion(rotation).dot(new THREE.Vector3(0,-1,0));
    const jaw = new THREE.Vector3(1,0,0).applyQuaternion(rotation);
    const heading = new THREE.Vector3(Math.cos(yaw),0,-Math.sin(yaw));
    return {miss:tip(arm).distanceTo(wanted), down, alignment:Math.abs(jaw.dot(heading))};
  }
  function solve(arm, wanted, yaw, start) {
    const angles = [...start];
    function error() {
      setPose(arm,angles);
      const {miss,down,alignment} = quality(arm,wanted,yaw);
      return miss**2 + .008*(1-down)**2 + .004*(1-alignment)**2;
    }
    let best = error();
    for (const step of [20,10,5,2,1,.4,.15]) {
      for (let attempt=0;attempt<28;attempt++) {
        const previous = best;
        for (let i=0;i<5;i++) {
          const angle = angles[i];
          let selected = angle;
          for (const sign of [-1,1]) {
            angles[i] = THREE.MathUtils.clamp(angle+sign*step,joints[i][1],joints[i][2]);
            const score = error();
            if (score<best) { best=score; selected=angles[i]; }
          }
          angles[i]=selected;
        }
        if (previous-best<1e-10) break;
      }
    }
    setPose(arm,angles);
    const result=quality(arm,wanted,yaw);
    setPose(arm,start);
    return {angles,...result};
  }

  function meshBounds(arm,padding) {
    const bounds=[];
    arm.obj.traverse(node=>{
      if (!node.isMesh) return;
      if (!node.geometry.boundingBox) node.geometry.computeBoundingBox();
      bounds.push(node.geometry.boundingBox.clone().applyMatrix4(node.matrixWorld).expandByScalar(padding));
    });
    return bounds;
  }

  function hasInterference(arm,other,phases,start) {
    const parked=meshBounds(other,.006);
    let collision=false;
    for (const [,from,to] of phases) {
      const steps=Math.max(1,Math.ceil(Math.max(...to.map((v,i)=>Math.abs(v-from[i])))/2));
      for (let sample=0;sample<=steps;sample++) {
        setPose(arm,from.map((v,i)=>v+(to[i]-v)*sample/steps));
        collision=meshBounds(arm,0).some(box=>parked.some(otherBox=>box.intersectsBox(otherBox)));
        if (collision) break;
      }
      if (collision) break;
    }
    setPose(arm,start);
    return collision;
  }
  function hasBObservations() {
    return el("replayScene").value === "b" &&
      document.querySelectorAll('[data-replay-view="b"] [data-b-count="1"]').length === 4;
  }
  function play() {
    const token = ++generation;
    contacts.visible=false;
    pickTarget.textContent = noTarget;
    if (!hasBObservations()) {
      status.value="집기 보류 · 네 카메라 각각에서 초록 B 하나가 확인되어야 해요.";
      return;
    }
    if (!placeBlock()) {
      status.value="조각 위치, 방향, 한 칸 길이를 확인해 주세요.";
      return;
    }
    arms.forEach((arm,i)=>{
      applyArm(sides[i],arm);
      arm.obj.updateMatrixWorld(true);
    });
    const candidates=[];
    const contactPoints=plan(layouts.b.cells,placement);
    const rejected={pose:0,interference:0};
    for (const [i,arm] of arms.entries()) {
      const start=joints.map((_,j)=>el(`${sides[i]}-joint-${j}`).valueAsNumber);
      for (const contact of contactPoints) {
        const [x,y,z]=contact.position;
        const target=new THREE.Vector3(x/1000,z/1000,-y/1000);
        const above=target.clone().add(new THREE.Vector3(0,.085,0));
        const yaw=radians(contact.yaw);
        const open=Math.min(100,(contact.width+5)*100/placement.width);
        const approach=solve(arm,above,yaw,[...start.slice(0,5),open]);
        const grasp=solve(arm,target,yaw,approach.angles);
        const miss=Math.max(approach.miss,grasp.miss);
        if (miss>.012 || grasp.down<.86 || grasp.alignment<.86) {
          rejected.pose++;
          continue;
        }
        const down=grasp.angles;
        const closed=[...down.slice(0,5),contact.width*100/placement.width];
        const phases=[
          ["목표 위로 접근",start,approach.angles,1300],
          ["계산된 접촉 높이로 하강",approach.angles,down,900],
          ["집게 닫기",down,closed,700],
          ["접촉 확인 필요 · 들어 올리기 보류",closed,closed,300],
        ];
        if (hasInterference(arm,arms[1-i],phases,start)) {
          rejected.interference++;
          continue;
        }
        const travel=phases.reduce((total,[,from,to])=>
          total+to.slice(0,5).reduce((sum,v,j)=>sum+Math.abs(v-from[j]),0),0);
        candidates.push({i,arm,phases,miss,contact,score:travel+miss*1000+contact.distance});
      }
    }
    candidates.sort((a,b)=>a.score-b.score);
    if (!candidates.length) {
      status.value=`집기 보류 · 접촉점 ${contactPoints.length}개 × 양팔 · 자세 실패 ${rejected.pose}개 · 간섭 ${rejected.interference}개`;
      draw();
      return;
    }
    const {i,arm,phases,miss,contact}=candidates[0];
    const side = i ? "오른팔" : "왼팔";
    const detail=`${side} · 접촉 폭 ${contact.width}mm · 닫힘 방향 ${contact.yaw}°`;
    const [x,y,z]=contact.position;
    pickTarget.textContent = JSON.stringify({
      source: "simulation",
      execution_allowed: false,
      frame: "sim_mat_corner",
      object_id: "soma_b_0",
      object_origin_mm: [placement.x, placement.y, 0],
      object_rpy_deg: [0, 0, placement.yaw],
      arm: sides[i],
      approach_mm: [x, y, z + 85],
      grasp_mm: [x, y, z],
      jaw_yaw_deg: contact.yaw,
      approach_direction: [0, 0, -1],
      jaw_width_mm: contact.width,
    }, null, 2);
    const yaw=radians(contact.yaw);
    contacts.children.forEach((dot,i)=>{
      const offset=(i===0?-1:1)*contact.width/2;
      dot.position.set((x+offset*Math.cos(yaw))/1000,z/1000,-(y+offset*Math.sin(yaw))/1000);
    });
    contacts.visible=true;
    let phaseStart;
    let index=0;
    function frame(now) {
      if (token!==generation) return;
      const [label,from,to,duration]=phases[index];
      phaseStart ??= now;
      const t=Math.min(1,(now-phaseStart)/duration);
      const blend=t*t*(3-2*t);
      setPose(arm,from.map((angle,j)=>angle+(to[j]-angle)*blend));
      status.value=`${detail} · ${label}`;
      draw();
      if (t===1) {
        if (++index===phases.length) {
          status.value=`${detail} · 목표점 오차 ${Math.round(miss*1000)}mm · 접촉 미확인, 들어 올리기 보류`;
          return;
        }
        phaseStart=now;
      }
      requestAnimationFrame(frame);
    }
    requestAnimationFrame(frame);
  }
  el("playPick").onclick=play;
  for (const id of ["pieceX","pieceY","pieceYaw","pieceSize"]) {
    el(id).oninput=()=>{
      ++generation;
      pickTarget.textContent = noTarget;
      contacts.visible=false;
      placeBlock();
      arms.forEach((arm,i)=>applyArm(sides[i],arm));
      status.value="조각 배치 변경 · 후보를 다시 계산해 주세요.";
      draw();
    };
  }
  el("replayScene").onchange=()=>{
    const complete=hasBObservations();
    ++generation;
    pickTarget.textContent = noTarget;
    for (const view of document.querySelectorAll("[data-replay-view]")) {
      view.hidden=view.dataset.replayView!==el("replayScene").value;
    }
    const selected=el("replayScene").value;
    el("fusion").textContent=complete ? "통합 관측 · 네 사진에서 초록 B 확인"
      : selected==="soma_z" ? "파랑 Z · 모서리 두 줄이 매트에 닿는 모의 자세입니다."
        : "선택한 촬영 묶음 · 일부 시점에만 사진이 있어요.";
    const layout=layouts[selected];
    setShape(layout);
    if (layout) {
      el("pieceX").value=layout.x;
      el("pieceY").value=layout.y;
      el("pieceYaw").value=layout.yaw;
    }
    contacts.visible=false;
    placeBlock();
    arms.forEach((arm,i)=>applyArm(sides[i],arm));
    status.value=complete?"":"집기 보류 · 네 카메라 관측 확인 필요";
    draw();
  };
}
