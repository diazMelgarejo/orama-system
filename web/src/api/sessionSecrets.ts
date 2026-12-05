import { apiFetch } from "./client";

/** Names and the word "set" only: the server never returns a value. */
export interface SessionSecretsListing {
  names: string[];
  status: Record<string, "set">;
}

export interface SessionSecretSaved {
  name: string;
  state: "set";
}

/** The two targets the backend can write; it decides which one, and says so. */
export type SessionSaveKind = "env" | "session-env";

export interface SessionSecretsSaveResult {
  kind: SessionSaveKind;
  file: string;
}

export interface SessionSecretsPurgeResult {
  purged: boolean;
  names: string[];
}

type Check<T> = (body: Record<string, unknown>) => body is Record<string, unknown> & T;

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function isNames(value: unknown): value is string[] {
  return Array.isArray(value) && value.every((name) => typeof name === "string");
}

const isListing: Check<SessionSecretsListing> = (body): body is Record<string, unknown> & SessionSecretsListing =>
  isNames(body.names) && isRecord(body.status) && Object.values(body.status).every((state) => state === "set");

const isSaved: Check<SessionSecretSaved> = (body): body is Record<string, unknown> & SessionSecretSaved =>
  typeof body.name === "string" && body.state === "set";

const isSaveResult: Check<SessionSecretsSaveResult> = (
  body,
): body is Record<string, unknown> & SessionSecretsSaveResult =>
  (body.kind === "env" || body.kind === "session-env") && typeof body.file === "string";

const isPurgeResult: Check<SessionSecretsPurgeResult> = (
  body,
): body is Record<string, unknown> & SessionSecretsPurgeResult =>
  typeof body.purged === "boolean" && isNames(body.names);

/** Refuse an answer of the wrong shape. The message never repeats the body, which could carry a value. */
async function checked<T>(request: Promise<unknown>, isExpected: Check<T>, what: string): Promise<T> {
  const body = await request;
  if (!isRecord(body) || !isExpected(body)) {
    throw new Error(`unexpected answer from the portal for ${what}`);
  }
  return body;
}

export function listSessionSecrets(signal?: AbortSignal): Promise<SessionSecretsListing> {
  return checked(apiFetch<unknown>("/api/session-secrets", { signal }), isListing, "the key listing");
}

/** The value travels in the body only: never in the path, a query string or a log. */
export function setSessionSecret(
  name: string,
  value: string,
  signal?: AbortSignal,
): Promise<SessionSecretSaved> {
  const request = apiFetch<unknown>(`/api/session-secrets/${encodeURIComponent(name)}`, {
    method: "PUT",
    body: { value },
    signal,
  });
  return checked(request, isSaved, "storing the key");
}

export function saveSessionSecrets(signal?: AbortSignal): Promise<SessionSecretsSaveResult> {
  const request = apiFetch<unknown>("/api/session-secrets/save", { method: "POST", signal });
  return checked(request, isSaveResult, "saving to file");
}

export function purgeSessionSecrets(signal?: AbortSignal): Promise<SessionSecretsPurgeResult> {
  const request = apiFetch<unknown>("/api/session-secrets", { method: "DELETE", signal });
  return checked(request, isPurgeResult, "forgetting the keys");
}
