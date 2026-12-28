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
          blue: '#163A5F',
          teal: '#4A90C8',
          ink: '#10243A',
          mist: '#F5F9FC',
          sage: '#B9D7F0',
          white: '#FFFFFF',
          slate: '#D4E4F2',
          text: '#3E5A73',
          muted: '#6B8296',
          border: '#B9D7F0',
          'sage-bg': '#EDF4FA',
          'blue-bg': '#EDF4FA',
          success: '#2E8B6E',
          warning: '#D89B3D',
          error: '#D9655F',
          info: '#4A90C8',
        },
      },
      ringColor: {
        DEFAULT: 'rgba(74, 144, 200, 0.28)',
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
