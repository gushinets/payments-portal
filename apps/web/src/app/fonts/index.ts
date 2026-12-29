import localFont from "next/font/local";

// Next requires literal loader arguments. Each declaration applies to all
// sources in the call, so only weights of the same subset can share a face.
const dmSansLatin = localFont({
  src: "./DMSans-400-700-latin.woff2",
  weight: "400 700",
  variable: "--font-dm-sans-latin",
  display: "swap",
  preload: false,
  adjustFontFallback: false,
  declarations: [{ prop: "unicode-range", value: "U+0000-00FF, U+0131, U+0152-0153, U+02BB-02BC, U+02C6, U+02DA, U+02DC, U+0304, U+0308, U+0329, U+2000-206F, U+20AC, U+2122, U+2191, U+2193, U+2212, U+2215, U+FEFF, U+FFFD" }]
});

const dmSansLatinExt = localFont({
  src: "./DMSans-400-700-latin-ext.woff2",
  weight: "400 700",
  variable: "--font-dm-sans-latin-ext",
  display: "swap",
  preload: false,
  adjustFontFallback: false,
  declarations: [{ prop: "unicode-range", value: "U+0100-02BA, U+02BD-02C5, U+02C7-02CC, U+02CE-02D7, U+02DD-02FF, U+0304, U+0308, U+0329, U+1D00-1DBF, U+1E00-1E9F, U+1EF2-1EFF, U+2020, U+20A0-20AB, U+20AD-20C4, U+2113, U+2C60-2C7F, U+A720-A7FF" }]
});

const notoSansLatin = localFont({
  src: "./NotoSans-400-800-latin.woff2",
  weight: "400 800",
  variable: "--font-noto-sans-latin",
  display: "swap",
  preload: false,
  adjustFontFallback: false,
  declarations: [{ prop: "unicode-range", value: "U+0000-00FF, U+0131, U+0152-0153, U+02BB-02BC, U+02C6, U+02DA, U+02DC, U+0304, U+0308, U+0329, U+2000-206F, U+20AC, U+2122, U+2191, U+2193, U+2212, U+2215, U+FEFF, U+FFFD" }]
});

const notoSansLatinExt = localFont({
  src: "./NotoSans-400-800-latin-ext.woff2",
  weight: "400 800",
  variable: "--font-noto-sans-latin-ext",
  display: "swap",
  preload: false,
  adjustFontFallback: false,
  declarations: [{ prop: "unicode-range", value: "U+0100-02BA, U+02BD-02C5, U+02C7-02CC, U+02CE-02D7, U+02DD-02FF, U+0304, U+0308, U+0329, U+1D00-1DBF, U+1E00-1E9F, U+1EF2-1EFF, U+2020, U+20A0-20AB, U+20AD-20C4, U+2113, U+2C60-2C7F, U+A720-A7FF" }]
});

const notoSansCyrillic = localFont({
  src: "./NotoSans-400-800-cyrillic.woff2",
  weight: "400 800",
  variable: "--font-noto-sans-cyrillic",
  display: "swap",
  preload: false,
  adjustFontFallback: false,
  declarations: [{ prop: "unicode-range", value: "U+0301, U+0400-045F, U+0490-0491, U+04B0-04B1, U+2116" }]
});

const notoSansCyrillicExt = localFont({
  src: "./NotoSans-400-800-cyrillic-ext.woff2",
  weight: "400 800",
  variable: "--font-noto-sans-cyrillic-ext",
  display: "swap",
  preload: false,
  adjustFontFallback: false,
  declarations: [{ prop: "unicode-range", value: "U+0460-052F, U+1C80-1C8A, U+20B4, U+2DE0-2DFF, U+A640-A69F, U+FE2E-FE2F" }]
});

const dmMonoLatin = localFont({
  src: [
    { path: "./DMMono-400-latin.woff2", weight: "400" },
    { path: "./DMMono-500-latin.woff2", weight: "500" }
  ],
  variable: "--font-dm-mono-latin",
  display: "swap",
  preload: false,
  adjustFontFallback: false,
  declarations: [{ prop: "unicode-range", value: "U+0000-00FF, U+0131, U+0152-0153, U+02BB-02BC, U+02C6, U+02DA, U+02DC, U+0304, U+0308, U+0329, U+2000-206F, U+20AC, U+2122, U+2191, U+2193, U+2212, U+2215, U+FEFF, U+FFFD" }]
});

const dmMonoLatinExt = localFont({
  src: [
    { path: "./DMMono-400-latin-ext.woff2", weight: "400" },
    { path: "./DMMono-500-latin-ext.woff2", weight: "500" }
  ],
  variable: "--font-dm-mono-latin-ext",
  display: "swap",
  preload: false,
  adjustFontFallback: false,
  declarations: [{ prop: "unicode-range", value: "U+0100-02BA, U+02BD-02C5, U+02C7-02CC, U+02CE-02D7, U+02DD-02FF, U+0304, U+0308, U+0329, U+1D00-1DBF, U+1E00-1E9F, U+1EF2-1EFF, U+2020, U+20A0-20AB, U+20AD-20C4, U+2113, U+2C60-2C7F, U+A720-A7FF" }]
});

export const portalFontVariables = [
  dmSansLatin.variable,
  dmSansLatinExt.variable,
  notoSansLatin.variable,
  notoSansLatinExt.variable,
  notoSansCyrillic.variable,
  notoSansCyrillicExt.variable,
  dmMonoLatin.variable,
  dmMonoLatinExt.variable
].join(" ");
