import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

const read = (relative) => readFileSync(new URL(`../${relative}`, import.meta.url), 'utf8');
const login = read('src/components/LoginScreen.tsx');
const reset = read('src/pages/ResetPassword.tsx');
const settings = read('src/pages/Settings.tsx');
const policy = read('src/lib/password.ts');

// Forgot-password entry point on the login screen, defaulting to email reset link.
assert.match(login, /data-testid="forgot-password-link"/);
assert.match(login, /Forgot password\? Reset with your email/);
assert.match(login, /switchMode\('forgot'\)/);
assert.match(login, /channel: 'email' as PasswordResetChannel/);
assert.match(login, /'Send reset link'/);
assert.match(login, /Open reset link/);

// Password rule: 1-6 characters everywhere.
assert.match(policy, /export const PASSWORD_MAX_LENGTH = 6;/);
assert.match(policy, /password\.length > PASSWORD_MAX_LENGTH/);
for (const [name, source] of [
  ['LoginScreen', login],
  ['ResetPassword', reset],
  ['Settings', settings],
]) {
  assert.doesNotMatch(source, /at least 10 characters|Minimum 10 characters|minLength=\{10\}/, name);
  assert.match(source, /passwordLengthError/, name);
  assert.match(source, /PASSWORD_HINT/, name);
}
assert.match(login, /maxLength=\{PASSWORD_MAX_LENGTH\}/);
assert.match(reset, /maxLength=\{PASSWORD_MAX_LENGTH\}/);
assert.match(settings, /maxLength=\{PASSWORD_MAX_LENGTH\}/);

console.log('Password policy and forgot-password checks passed.');
