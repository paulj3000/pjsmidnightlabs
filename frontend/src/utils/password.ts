export const PASSWORD_HINT = 'At least 12 characters, including upper-case, lower-case and a number.';

export function passwordProblem(password: string): string | null {
  if (password.length < 12) return 'Password must be at least 12 characters.';
  if (!/[a-z]/.test(password) || !/[A-Z]/.test(password) || !/[0-9]/.test(password)) {
    return 'Password must include upper-case, lower-case and a number.';
  }
  return null;
}
