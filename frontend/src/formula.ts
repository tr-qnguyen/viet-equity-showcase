// Arithmetic of the user's own formula rows (CustomFormulas.tsx): A op B for one year; null = not computable.
export type Op = "+" | "-" | "*" | "/";

export function apply(a: number | null | undefined, op: Op, b: number | null | undefined): number | null {
  if (a === null || a === undefined || b === null || b === undefined || !Number.isFinite(a) || !Number.isFinite(b)) return null;
  if (op === "/" && b === 0) return null;                 // no division by zero: shown as a dash
  const v = op === "+" ? a + b : op === "-" ? a - b : op === "*" ? a * b : a / b;
  return Number.isFinite(v) ? v : null;
}
