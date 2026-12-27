export const PASSWORD_MAX_LENGTH = 6;
export const PASSWORD_HINT = `Maximum ${PASSWORD_MAX_LENGTH} characters.`;

export const passwordLengthError = (password: string): string | null =>
  password.length < 1
    ? 'Enter a password.'
    : password.length > PASSWORD_MAX_LENGTH
      ? `Use a password of no more than ${PASSWORD_MAX_LENGTH} characters.`
      : null;
