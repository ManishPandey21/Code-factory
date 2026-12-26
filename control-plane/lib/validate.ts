// Runtime checks for the factory API's responses. TypeScript types vanish at runtime, so a
// response whose shape drifted from lib/types.ts (an older factory, a renamed field) used to be
// cast and then fail deep inside a component, or quietly render wrong. Each endpoint's response
// now goes through a check that names the first field that does not fit, and the console shows
// that instead of the screen.
//
// The checks are deliberately tolerant where the console is: extra fields are allowed (the
// factory may add fields before the console uses them), and enum-like strings are checked as
// strings, so a new ticket state still renders. They are strict about what would break a
// component: a missing field, a wrong type, an array that is not an array.

export class ApiShapeError extends Error {
  constructor(readonly endpoint: string, readonly path: string, readonly expected: string, readonly got: unknown) {
    super(`Unexpected response from the factory API (${endpoint}): ${path} should be ${expected}, got ${describe(got)}`);
    this.name = 'ApiShapeError';
  }
}

class Mismatch {
  constructor(readonly path: string, readonly expected: string, readonly got: unknown) {}
}

function describe(value: unknown): string {
  if (value === null) return 'null';
  if (value === undefined) return 'nothing';
  if (Array.isArray(value)) return 'an array';
  return typeof value === 'object' ? 'an object' : `${typeof value} ${JSON.stringify(value).slice(0, 40)}`;
}

/** Checks a value and returns it typed, or throws a Mismatch naming where it went wrong. */
export type Check<T> = (value: unknown, path: string) => T;

function fail(path: string, expected: string, got: unknown): never {
  throw new Mismatch(path, expected, got);
}

/** A string; `T` narrows the type for enum-like fields without rejecting unknown values. */
export const str = <T extends string = string>(): Check<T> => (v, p) =>
  (typeof v === 'string' ? (v as T) : fail(p, 'a string', v));

export const num = (): Check<number> => (v, p) =>
  (typeof v === 'number' && Number.isFinite(v) ? v : fail(p, 'a number', v));

export const bool = (): Check<boolean> => (v, p) => (typeof v === 'boolean' ? v : fail(p, 'true or false', v));

/** Exactly this value: for the tag that tells a union's cases apart. */
export const lit = <T extends string | number | boolean | null>(value: T): Check<T> => (v, p) =>
  (v === value ? value : fail(p, JSON.stringify(value), v));

/** Anything at all: for fields the console only displays as JSON. */
export const any = <T = unknown>(): Check<T> => (v) => v as T;

export const nullable = <T>(check: Check<T>): Check<T | null> => (v, p) => (v === null ? null : check(v, p));

/** A field the factory may leave out. */
export const optional = <T>(check: Check<T>): Check<T | undefined> => (v, p) => (v === undefined ? undefined : check(v, p));

export const arr = <T>(item: Check<T>): Check<T[]> => (v, p) =>
  (Array.isArray(v) ? v.map((x, i) => item(x, `${p}[${i}]`)) : fail(p, 'an array', v));

function isObject(v: unknown): v is Record<string, unknown> {
  return typeof v === 'object' && v !== null && !Array.isArray(v);
}

/**
 * Keep a value only if it passes; otherwise leave it out. For data the factory stores as written
 * by an agent (an INVALID planner proposal), where one bad field must not hide the rest.
 */
export const lenient = <T>(check: Check<T>): Check<T | undefined> => (v, p) => {
  try {
    return check(v, p);
  } catch (error) {
    if (error instanceof Mismatch) return undefined;
    throw error;
  }
};

/** An object with string keys whose values all pass `value`. */
export const record = <T>(value: Check<T>): Check<Record<string, T>> => (v, p) => {
  if (!isObject(v)) fail(p, 'an object', v);
  return Object.fromEntries(Object.entries(v).map(([k, x]) => [k, value(x, `${p}.${k}`)]));
};

type Shape<T> = { [K in keyof T]-?: Check<T[K]> };

/**
 * An object with these fields. The shape must name every field of `T` (the compiler checks
 * that), so a field added to lib/types.ts cannot go unchecked. Extra fields pass through.
 */
export const obj = <T extends object>(shape: Shape<T>): Check<T> => (v, p) => {
  if (!isObject(v)) fail(p, 'an object', v);
  const out: Record<string, unknown> = { ...v };
  for (const [key, check] of Object.entries(shape) as [string, Check<unknown>][]) {
    const value = check(v[key], `${p}.${key}`);
    if (value !== undefined) out[key] = value;
    else delete out[key];
  }
  return out as T;
};

/** The first check that accepts the value; for unions such as derived-record kinds. */
export const either = <A, B>(a: Check<A>, b: Check<B>, expected: string): Check<A | B> => (v, p) => {
  try {
    return a(v, p);
  } catch (error) {
    if (!(error instanceof Mismatch)) throw error;
    try {
      return b(v, p);
    } catch (second) {
      if (!(second instanceof Mismatch)) throw second;
      return fail(p, expected, v);
    }
  }
};

/** Run an endpoint's check, turning a mismatch into an ApiShapeError that names the endpoint. */
export function validate<T>(endpoint: string, check: Check<T>, value: unknown): T {
  try {
    return check(value, endpoint);
  } catch (error) {
    if (error instanceof Mismatch) throw new ApiShapeError(endpoint, error.path, error.expected, error.got);
    throw error;
  }
}
