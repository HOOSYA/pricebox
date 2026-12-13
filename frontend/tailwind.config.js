/** @type {import('tailwindcss').Config} */
export default {
  content: ['./index.html', './src/**/*.{vue,ts}'],
  darkMode: 'class',
  theme: {
    extend: {
      colors: {
        // Фирменная бордовая гамма
        // Фирменная гамма: CSS-переменные (src/composables/brand.ts пересчитывает их из цвета компании)
        wine: Object.fromEntries([50, 100, 200, 300, 400, 500, 600, 700, 800, 900, 950]
          .map((k) => [k, `rgb(var(--wine-${k}) / <alpha-value>)`])),
        cream: 'rgb(var(--cream) / <alpha-value>)',
        ink: { DEFAULT: 'rgb(var(--ink) / <alpha-value>)', soft: 'rgb(var(--ink-soft) / <alpha-value>)' },
        night: { DEFAULT: 'rgb(var(--night) / <alpha-value>)', card: 'rgb(var(--night-card) / <alpha-value>)', line: 'rgb(var(--night-line) / <alpha-value>)' },
      },
      fontFamily: {
        sans: ['"Inter Variable"', 'system-ui', '-apple-system', 'Segoe UI', 'Roboto', 'sans-serif'],
        serif: ['"Playfair Display"', 'Georgia', 'serif'],
      },
      boxShadow: {
        card: '0 1px 2px rgba(59,7,22,.04), 0 6px 20px rgba(59,7,22,.06)',
        lift: '0 10px 30px rgba(59,7,22,.14)',
      },
      borderRadius: { '4xl': '2rem' },
    },
  },
  plugins: [],
}
