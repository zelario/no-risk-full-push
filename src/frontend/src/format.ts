/** Write a lap time as the game does, such as 1:27.704. */
export function formatLap(seconds: number, decimals = 3): string {
  const units = Math.round(seconds * 10 ** decimals); // rounded first, so 59.9996 becomes 1:00.000
  const minute = 60 * 10 ** decimals;
  return `${Math.floor(units / minute)}:${((units % minute) / 10 ** decimals).toFixed(decimals).padStart(3 + decimals, "0")}`;
}
