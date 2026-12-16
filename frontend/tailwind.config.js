/** @type {import('tailwindcss').Config} */
export default {
  content: ['./index.html', './src/**/*.{ts,tsx}'],
  corePlugins: {
    preflight: false,
  },
  theme: {
    extend: {
      colors: {
        med: {
          blue: '#f97316',
          teal: '#fdba74',
          ink: '#000000',
          mist: '#111111',
        },
      },
      boxShadow: {
        card: '0 14px 40px rgba(249, 115, 22, 0.16)',
      },
      borderRadius: {
        card: '18px',
      },
    },
  },
  plugins: [],
};
