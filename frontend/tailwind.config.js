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
          blue: '#40566B',
          teal: '#78958A',
          ink: '#263238',
          mist: '#F6F6F1',
          sage: '#B9C9BE',
          white: '#FFFFFF',
          slate: '#E5E8E2',
          text: '#68746F',
          muted: '#929C96',
          border: '#E2E6E1',
          'sage-bg': '#EEF3EF',
          'blue-bg': '#EDF2F6',
          success: '#477B62',
          warning: '#B88742',
          error: '#B65F5F',
          info: '#527A9B',
        },
      },
      ringColor: {
        DEFAULT: 'rgba(120, 149, 138, 0.28)',
      },
      ringOffsetColor: {
        DEFAULT: '#FFFFFF',
      },
      boxShadow: {
        card: '0 2px 8px rgba(38, 50, 56, 0.06)',
      },
      borderRadius: {
        card: '12px',
      },
    },
  },
  plugins: [],
};
