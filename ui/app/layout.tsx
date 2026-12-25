import type { Metadata, Viewport } from "next";
import { Geist, Geist_Mono } from "next/font/google";
import "./globals.css";
import "./responsive.css";

const geistSans = Geist({
  variable: "--font-geist-sans",
  subsets: ["latin"],
});

const geistMono = Geist_Mono({
  variable: "--font-geist-mono",
  subsets: ["latin"],
});

const SITE_TITLE =
  "cloudSVG — Free PNG, JPG & WebP to SVG Vectorizer & Gemini Logo Remover";
const SITE_DESCRIPTION =
  "Free, 100% private browser-based raster to SVG vector converter and Gemini star watermark remover. Convert PNG, JPG, WebP, GIF, and BMP images into crisp scalable SVG vectors, remove the Gemini sparkle logo pixel-by-pixel, remove backgrounds, edit SVG color palettes, round corners, and batch-export SVGs as ZIP — all locally in your browser with zero uploads.";

export const viewport: Viewport = {
  width: "device-width",
  initialScale: 1,
  themeColor: "#f7f4ec",
};

export const metadata: Metadata = {
  title: {
    default: SITE_TITLE,
    template: "%s | cloudSVG",
  },
  description: SITE_DESCRIPTION,
  applicationName: "cloudSVG",
  category: "Design & Vector Graphics Tools",
  keywords: [
    "PNG to SVG",
    "JPG to SVG",
    "WebP to SVG",
    "raster to vector converter",
    "image to SVG",
    "free SVG vectorizer",
    "online SVG tracer",
    "client-side SVG converter",
    "Gemini logo remover",
    "Gemini star remover",
    "Gemini watermark remover",
    "Nano Banana watermark remover",
    "remove Gemini sparkle from image",
    "remove background from image",
    "SVG color palette editor",
    "SVG corner radius editor",
    "bulk image to SVG converter",
    "cloudSVG",
  ],
  authors: [{ name: "Avdesh Jadon" }],
  creator: "Avdesh Jadon",
  publisher: "cloudSVG",
  robots: {
    index: true,
    follow: true,
    googleBot: {
      index: true,
      follow: true,
      "max-image-preview": "large",
      "max-snippet": -1,
      "max-video-preview": -1,
    },
  },
  openGraph: {
    type: "website",
    locale: "en_US",
    siteName: "cloudSVG",
    title: SITE_TITLE,
    description: SITE_DESCRIPTION,
    images: [
      {
        url: "/logo.svg",
        width: 512,
        height: 512,
        alt: "cloudSVG — Raster to Vector & Gemini Logo Remover",
      },
    ],
  },
  twitter: {
    card: "summary_large_image",
    title: SITE_TITLE,
    description: SITE_DESCRIPTION,
    images: ["/logo.svg"],
  },
  icons: {
    icon: "/icon.svg",
    apple: "/logo.svg",
  },
};

const jsonLd = {
  "@context": "https://schema.org",
  "@graph": [
    {
      "@type": "WebApplication",
      name: "cloudSVG",
      applicationCategory: "DesignApplication",
      operatingSystem: "Any (Web Browser)",
      offers: {
        "@type": "Offer",
        price: "0",
        priceCurrency: "USD",
      },
      description: SITE_DESCRIPTION,
      creator: {
        "@type": "Person",
        name: "Avdesh Jadon",
      },
      featureList: [
        "Convert PNG, JPG, WebP, GIF, and BMP to crisp scalable SVG in browser",
        "Remove Gemini and Nano Banana corner star watermark pixel-by-pixel",
        "Save cleaned images as lossless PNG or convert directly to SVG",
        "One-click edge background removal for transparent SVGs",
        "Interactive SVG color palette replacement and path outline inspection",
        "Smart SVG corner detection and corner radius rounding",
        "Bulk multi-image vectorization with one-click ZIP download",
        "100% private client-side WebAssembly processing with zero server uploads",
      ],
    },
    {
      "@type": "FAQPage",
      mainEntity: [
        {
          "@type": "Question",
          name: "How does cloudSVG convert PNG and JPG images to SVG?",
          acceptedAnswer: {
            "@type": "Answer",
            text: "cloudSVG uses a Rust and WebAssembly vectorization engine that runs directly inside your browser to trace raster images into clean, editable SVG paths without uploading your files to any server.",
          },
        },
        {
          "@type": "Question",
          name: "How does the Gemini Logo Remover work?",
          acceptedAnswer: {
            "@type": "Answer",
            text: "The built-in Gemini Logo Remover reverses the alpha blend of the corner sparkle star pixel-by-pixel locally in your browser. After removing the star, you can either save the clean lossless PNG or generate an SVG directly.",
          },
        },
        {
          "@type": "Question",
          name: "Are my images uploaded to a server?",
          acceptedAnswer: {
            "@type": "Answer",
            text: "No. Both SVG vectorization and Gemini watermark removal run 100% locally in your browser. Your images never leave your device.",
          },
        },
      ],
    },
  ],
};

export default function RootLayout({ children }: LayoutProps<"/">) {
  return (
    <html
      lang="en"
      className={`${geistSans.variable} ${geistMono.variable} h-full antialiased`}
    >
      <body className="min-h-full flex flex-col">
        <script
          type="application/ld+json"
          dangerouslySetInnerHTML={{ __html: JSON.stringify(jsonLd) }}
        />
        {children}
      </body>
    </html>
  );
}
