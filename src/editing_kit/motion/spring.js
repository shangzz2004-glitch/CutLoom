const springBounds = {mass:[0.01,100], damping:[0,1000], stiffness:[0.01,10000]};
function springValue(frame, fps, spring) {
  for (const [key,[low,high]] of Object.entries(springBounds)) {
    const v = spring[key];
    if (!Number.isFinite(v) || v < low || v > high) throw RangeError("spring."+key+" 超出允许范围");
  }
  if (!Number.isFinite(frame) || !Number.isFinite(fps) || fps <= 0) throw RangeError("无效的 frame 或 fps");
  const t = Math.max(0, frame / fps);
  if (t === 0) return 0;
  const decay = spring.damping / (2 * spring.mass);
  const omega2 = spring.stiffness / spring.mass;
  const delta = decay * decay - omega2;
  if (delta <= 1e-10 * omega2 && decay > 0 && decay * t > 50) return 1;
  if (Math.abs(delta) <= 1e-10 * omega2) {
    return 1 - Math.exp(-decay * t) * (1 + decay * t);
  }
  const rate = Math.sqrt(Math.abs(delta));
  if (delta < 0) {
    if (spring.overshoot_clamping && rate * t >= Math.PI / 2 + Math.atan(decay / rate)) return 1;
    let angle = rate * t;
    if (!Number.isFinite(angle)) {
      let halvings = 0;
      while (!Number.isFinite(angle)) {
        frame *= 0.5;
        halvings++;
        angle = rate * (frame / fps);
      }
      const tau = 2 * Math.PI;
      angle %= tau;
      for (let i=0; i<halvings; i++) angle = (2 * angle) % tau;
    }
    const residual = Math.cos(angle) + decay / rate * Math.sin(angle);
    const envelope = decay ? Math.exp(-decay * t) : 1;
    return 1 - envelope * residual;
  }
  const slow = -omega2 / (decay + rate);
  const fast = -decay - rate;
  return 1 - (slow * Math.exp(fast * t) - fast * Math.exp(slow * t)) / (2 * rate);
}
