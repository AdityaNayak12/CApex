/** @type {import('tailwindcss').Config} */
const brandPalette = {
  charcoal: "#222831",
  slate: "#31363F",
  teal: "#76ABAE",
  light: "#EEEEEE",
};

const roleMap = ({ light, accent, border, surface, deep }) => ({
  50: light,
  100: light,
  200: light,
  300: light,
  400: accent,
  500: accent,
  600: border,
  700: surface,
  800: surface,
  850: surface,
  900: deep,
  950: deep,
});

const brandColors = {
  slate: roleMap({ light: brandPalette.light, accent: brandPalette.teal, border: brandPalette.teal, surface: brandPalette.slate, deep: brandPalette.charcoal }),
  indigo: roleMap({ light: brandPalette.light, accent: brandPalette.teal, border: brandPalette.slate, surface: brandPalette.slate, deep: brandPalette.charcoal }),
  emerald: roleMap({ light: brandPalette.light, accent: brandPalette.teal, border: brandPalette.teal, surface: brandPalette.teal, deep: brandPalette.slate }),
  amber: roleMap({ light: brandPalette.light, accent: brandPalette.light, border: brandPalette.slate, surface: brandPalette.slate, deep: brandPalette.charcoal }),
  rose: roleMap({ light: brandPalette.light, accent: brandPalette.light, border: brandPalette.teal, surface: brandPalette.teal, deep: brandPalette.charcoal }),
  blue: roleMap({ light: brandPalette.light, accent: brandPalette.light, border: brandPalette.slate, surface: brandPalette.slate, deep: brandPalette.charcoal }),
  cyan: roleMap({ light: brandPalette.light, accent: brandPalette.teal, border: brandPalette.slate, surface: brandPalette.slate, deep: brandPalette.charcoal }),
};

export default {
  content: [
    "./index.html",
    "./src/**/*.{js,ts,jsx,tsx}",
  ],
  theme: {
    extend: {
      colors: {
        ...brandColors,
        white: brandPalette.light,
      },
    },
  },
  plugins: [],
}
