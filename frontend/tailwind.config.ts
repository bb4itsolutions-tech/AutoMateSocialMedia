import type { Config } from "tailwindcss";

const config: Config = {
  darkMode: ["class"],
  content: [
    "./pages/**/*.{js,ts,jsx,tsx,mdx}",
    "./components/**/*.{js,ts,jsx,tsx,mdx}",
    "./app/**/*.{js,ts,jsx,tsx,mdx}",
  ],
  theme: {
    extend: {
      fontFamily: { sans: ['"Segoe UI"', "system-ui", "sans-serif"] },
      colors: {
        slate: { 950:"#0b0c10",900:"#15161d",800:"#21232c",700:"#383a49",500:"#8d91a4",400:"#a4a7ba",300:"#c2c4d2",200:"#dedfea" },
        purple: { 200:"#ddd3ff",300:"#c7b6ff",400:"#ac94ff",500:"#916bff",600:"#754bea",700:"#6239d2" },
        border: "hsl(var(--border))",
        input: "hsl(var(--input))",
        ring: "hsl(var(--ring))",
        background: "hsl(var(--background))",
        foreground: "hsl(var(--foreground))",
      },
    },
  },
  plugins: [],
};

export default config;
