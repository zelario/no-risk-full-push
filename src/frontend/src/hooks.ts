import { useEffect, useRef, useState } from "react";
import type { Telemetry } from "./api";

const TWEEN_MILLISECONDS = 420;

/** Move a list of numbers smoothly to its new values. A change midway starts from where it is. */
export function useTween(target: number[], milliseconds = TWEEN_MILLISECONDS): number[] {
  const [values, setValues] = useState(target);
  const current = useRef(target);
  const key = target.join();

  useEffect(() => {
    const start = current.current;
    const reducedMotion = matchMedia("(prefers-reduced-motion: reduce)").matches;
    const show = (next: number[]) => {
      current.current = next;
      setValues(next);
    };
    if (reducedMotion || start.length !== target.length) return show(target);
    if (start.every((value, index) => value === target[index])) return;

    const startTime = performance.now();
    let frame = requestAnimationFrame(function step(now) {
      const progress = Math.min(Math.max((now - startTime) / milliseconds, 0), 1);
      const eased = 1 - (1 - progress) ** 4;
      show(progress === 1 ? target : target.map((end, index) => start[index] + (end - start[index]) * eased));
      if (progress < 1) frame = requestAnimationFrame(step);
    });
    return () => cancelAnimationFrame(frame);
    // "key" stands for the content of "target", which is a new array on every render.
  }, [key]);

  return values;
}

/** Follow the game. Reconnects by itself when the server restarts. */
export function useTelemetry(): Telemetry | null {
  const [telemetry, setTelemetry] = useState<Telemetry | null>(null);

  useEffect(() => {
    let socket: WebSocket;
    let retry: number;
    let closed = false;
    const connect = () => {
      socket = new WebSocket(`${location.origin.replace("http", "ws")}/ws/telemetry`);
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
