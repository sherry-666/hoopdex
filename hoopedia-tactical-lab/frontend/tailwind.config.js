/** @type {import('tailwindcss').Config} */
export default {
  content: ['./index.html', './src/**/*.{ts,tsx}'],
  theme: {
    extend: {
      colors: {
        lab: {
          bg: '#090d16',
          panel: '#111827',
          panel2: '#162033',
          border: '#1f2d46',
          accent: '#3b82f6',
          amber: '#f59e0b',
          crimson: '#ef4444',
          emerald: '#10b981',
        },
      },
    },
  },
  plugins: [],
};
