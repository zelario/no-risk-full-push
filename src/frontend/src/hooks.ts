import { useEffect, useRef, useState } from "react";
import type { Telemetry } from "./api";

const TWEEN_MILLISECONDS = 420;

/** Move a list of numbers smoothly to its new values. A change midway starts from where it is. */
export function useTween(
  target: number[],
  milliseconds = TWEEN_MILLISECONDS,
): number[] {
  const [values, setValues] = useState(target);
  const current = useRef(target);
  const key = target.join();

  useEffect(() => {
    const start = current.current;
    const reducedMotion = matchMedia(
      "(prefers-reduced-motion: reduce)",
    ).matches;
    const show = (next: number[]) => {
      current.current = next;
      setValues(next);
    };
    if (reducedMotion || start.length !== target.length) return show(target);
    if (start.every((value, index) => value === target[index])) return;

    const startTime = performance.now();
    let frame = requestAnimationFrame(function step(now) {
      const progress = Math.min(
        Math.max((now - startTime) / milliseconds, 0),
        1,
      );
      const eased = 1 - (1 - progress) ** 4;
      show(
        progress === 1
          ? target
          : target.map(
              (end, index) => start[index] + (end - start[index]) * eased,
            ),
      );
      if (progress < 1) frame = requestAnimationFrame(step);
    });
    return () => cancelAnimationFrame(frame);
    // "key" stands for the content of "target", which is a new array on every render.
  }, [key]);

  return values;
}

/** Drive a 0..1 lap progress at 60 FPS via callback (zero React re-renders per frame), wrapping across the finish line. */
export function useSmoothProgressFrame(
  target: number | null,
  onFrame: (progress: number) => void,
): void {
  const onFrameRef = useRef(onFrame);
  onFrameRef.current = onFrame;
  const currentRef = useRef<number | null>(target);
  const targetRef = useRef<number | null>(target);
  const velocityRef = useRef(0);
  const lastPacketTimeRef = useRef(0);

  useEffect(() => {
    const now = performance.now();
    if (target === null) {
      currentRef.current = null;
      targetRef.current = null;
      velocityRef.current = 0;
      return;
    }

    const reducedMotion = matchMedia(
      "(prefers-reduced-motion: reduce)",
    ).matches;
    const prevTarget = targetRef.current;
    const dt = (now - lastPacketTimeRef.current) / 1000;
    lastPacketTimeRef.current = now;

    if (reducedMotion || prevTarget === null || currentRef.current === null) {
      currentRef.current = target;
      targetRef.current = target;
      velocityRef.current = 0;
      onFrameRef.current(target);
      return;
    }

    // Shortest signed arc on the 0..1 lap circle (handles 0.99 -> 0.01 across the line).
    let delta = target - prevTarget;
    if (delta < -0.5) delta += 1;
    else if (delta > 0.5) delta -= 1;

    // Large jump (replay scrub / flashback) snaps immediately instead of flying across the track.
    if (Math.abs(delta) > 0.15) {
      currentRef.current = target;
      targetRef.current = target;
      velocityRef.current = 0;
      onFrameRef.current(target);
      return;
    }

    if (dt > 0.005 && dt < 0.5 && delta > 0) {
      const measured = delta / dt;
      velocityRef.current =
        velocityRef.current > 0
          ? velocityRef.current * 0.65 + measured * 0.35
          : measured;
    } else if (delta <= 0) {
      velocityRef.current = 0;
    }
    targetRef.current = target;
  }, [target]);

  useEffect(() => {
    if (target === null) return;
    if (matchMedia("(prefers-reduced-motion: reduce)").matches) return;

    let frame = 0;
    let lastFrameTime = performance.now();
    const tick = (now: number) => {
      const dt = Math.min((now - lastFrameTime) / 1000, 0.05);
      lastFrameTime = now;
      const cur = currentRef.current;
      const tgt = targetRef.current;
      if (cur !== null && tgt !== null) {
        let gap = tgt - cur;
        if (gap < -0.5) gap += 1;
        else if (gap > 0.5) gap -= 1;

        const sincePacket = (now - lastPacketTimeRef.current) / 1000;
        // Stop extrapolating shortly after packets stop so pausing the game does not overshoot.
        const maxLead = Math.min(0.012, velocityRef.current * 0.06);
        const speed =
          sincePacket < 0.12 && gap > -maxLead ? velocityRef.current : 0;
        const step = speed * dt + gap * Math.min(1, dt * 16);
        if (Math.abs(step) > 0.00003) {
          const next = (((cur + step) % 1) + 1) % 1;
          currentRef.current = next;
          onFrameRef.current(next);
        }
      }
      frame = requestAnimationFrame(tick);
    };
    frame = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(frame);
  }, [target !== null]);
}

/** Follow the game. Reconnects by itself when the server restarts. */
export function useTelemetry(): Telemetry | null {
  const [telemetry, setTelemetry] = useState<Telemetry | null>(null);

  useEffect(() => {
    let socket: WebSocket;
    let retry: number;
    let closed = false;
    const connect = () => {
      socket = new WebSocket(
        `${location.origin.replace("http", "ws")}/ws/telemetry`,
      );
      socket.onmessage = (event) => setTelemetry(JSON.parse(event.data));
      socket.onclose = () => {
        if (closed) return;
        setTelemetry(null);
        retry = window.setTimeout(connect, 2000);
      };
    };
    connect();
    return () => {
      closed = true;
      clearTimeout(retry);
      socket.close();
    };
  }, []);

  return telemetry;
}
