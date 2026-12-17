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
          blue: '#5C3A21',
          teal: '#8B5E3C',
          ink: '#2B1B12',
          mist: '#FBF8F5',
          sage: '#C4A484',
          white: '#FFFFFF',
          slate: '#D8CFC4',
          text: '#5A3E2B',
          muted: '#7A5A43',
          border: '#C4A484',
          'sage-bg': '#F7F2ED',
          'blue-bg': '#F7F2ED',
          success: '#477B62',
          warning: '#B88742',
          error: '#B65F5F',
          info: '#8B5E3C',
        },
      },
      ringColor: {
        DEFAULT: 'rgba(139, 94, 60, 0.28)',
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
