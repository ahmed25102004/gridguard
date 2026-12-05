import React from "react";
import Link from "next/link";
import {
  Zap,
  Layers,
  MapPin,
  Sparkles,
  ArrowRight,
  Radio,
  Lock,
  Smartphone,
  Wrench,
  CheckCircle2,
  FileText,
  Terminal,
  Wifi,
  Home,
} from "lucide-react";
import { TeamSection } from "../components/home/TeamSection";
import { PlatformStoryAnimation } from "../components/home/PlatformStoryAnimation";

const CAPABILITIES = [
  {
    icon: Sparkles,
    name: "Predictive ML Diagnostics",
    badge: "CatBoost & XGBoost",
    color: "bg-[#EDE7F6] text-[#4527A0] border-[#B39DDB]",
    description:
      "Predicts transformer health index (THI), remaining useful life (RUL), and winding thermal anomalies from multi-sensor IoT telemetry.",
  },
  {
    icon: MapPin,
    name: "Spatial Radar (PostGIS)",
    badge: "PostGIS 3.4",
    color: "bg-[#E3F2FD] text-[#0D47A1] border-[#90CAF9]",
    description:
      "Real-time geospatial radar calculating radial query distances from substations, tracking transmission lines, and geofencing field assets.",
  },
  {
    icon: Radio,
    name: "Hardened MQTT Broker",
    badge: "EMQX 5.8 · TLS 1.3",
    color: "bg-[#E8F5E9] text-[#2E7D32] border-[#A5D6A7]",
    description:
      "High-throughput SCADA telemetry broker with mutual TLS (mTLS), modern cipher suites, dynamic Topic ACL, and default-deny protection.",
  },
  {
    icon: Lock,
    name: "Substation Tenant Scoping",
    badge: "OWASP API1:2023",
    color: "bg-[#E3F2FD] text-[#1565C0] border-[#90CAF9]",
    description:
      "Server-side BOLA authorization middleware ensuring authenticated substation engineers access only their assigned assets with zero data leakage.",
  },
  {
    icon: FileText,
    name: "RAG OEM Knowledge AI",
    badge: "Hybrid Vector Search",
    color: "bg-[#FFF8E1] text-[#E65100] border-[#FFCC80]",
    description:
      "Semantic search across technical operation manuals (ABB, Siemens, Schneider) with hybrid dense-sparse vector retrieval and clickable PDF citations.",
  },
  {
    icon: Smartphone,
    name: "Field Engineer Mobile App",
    badge: "Android · Offline-First",
    color: "bg-[#E0F2F1] text-[#00695C] border-[#80CBC4]",
    description:
      "Field application with QR/barcode asset scanning, AES-256 SQLCipher encrypted storage, work order dispatch, and automated background sync.",
  },
  {
    icon: Wrench,
    name: "Automated Work Order Dispatch",
    badge: "SLA Optimization",
    color: "bg-[#FFEBEE] text-[#C62828] border-[#EF9A9A]",
    description:
      "Transforms predictive anomaly alerts into structured work orders, auto-routing them to nearest available field technicians with audit trails.",
  },
  {
    icon: Terminal,
    name: "DevSecOps & SAST Pipeline",
    badge: "Bandit CI Gate",
    color: "bg-[#ECEFF1] text-[#263238] border-[#CFD8DC]",
    description:
      "Automated Bandit static application security testing in GitHub Actions, container vulnerability scans, and telemetry burst simulators.",
  },
];

const ARCHITECTURE_STEPS = [
  {
    step: "01",
    title: "IoT Telemetry Ingestion",
    body: "ESP32 sensors & hardware simulators stream high-frequency telemetry over MQTT TLS 1.3 on port 8883 with mTLS verification.",
    icon: Radio,
  },
  {
    step: "02",
    title: "Tenant Scoping & BOLA Defense",
    body: "FastAPI middleware intercepts every request, validates JWT claims, and enforces fail-closed tenant filters on database queries.",
    icon: Lock,
  },
  {
    step: "03",
    title: "AI ML & RAG Diagnostics",
    body: "Gradient boosting models compute health indices while hybrid vector search retrieves exact OEM repair steps from technical manuals.",
    icon: Sparkles,
  },
  {
    step: "04",
    title: "Spatial Radar & Auto-Dispatch",
    body: "PostGIS engine computes proximity to nearest technicians and auto-generates prioritised work orders with SLA deadlines.",
    icon: MapPin,
  },
  {
    step: "05",
    title: "Mobile Field Resolution",
    body: "Technicians receive instant push alerts, execute maintenance workflows offline, and submit cryptographic completion sign-offs.",
    icon: Smartphone,
  },
];

const TECH_BADGES = [
  { label: "Next.js 14 App Router", category: "Frontend" },
  { label: "FastAPI & SQLAlchemy", category: "Backend" },
  { label: "PostgreSQL Identity & RBAC", category: "Authentication" },
  { label: "PostgreSQL 16 & PostGIS", category: "Database" },
  { label: "EMQX 5.8 (TLS 1.3 / mTLS)", category: "IoT Broker" },
  { label: "CatBoost & XGBoost ML", category: "Intelligence" },
  { label: "Vector RAG & PyMuPDF", category: "Knowledge Base" },
  { label: "Android Kotlin & SQLCipher", category: "Mobile App" },
  { label: "Docker Compose", category: "Infrastructure" },
  { label: "Bandit SAST Pipeline", category: "DevSecOps" },
];

export default function HomePage() {
  return (
    <div className="min-h-screen bg-[#F4F7FC] text-[#0D1B2A] selection:bg-[#1565C0] selection:text-white">
      {/* Electric Blue Top AppBar (Matching SmartGrid Mobile Header) */}
      <header className="sticky top-0 z-50 bg-gradient-to-r from-[#093170] via-[#0D47A1] to-[#1565C0] text-white shadow-sm">
        <div className="mx-auto flex h-16 max-w-7xl items-center justify-between gap-4 px-4 sm:px-6 lg:px-8">
          <Link href="/" className="flex items-center gap-3 group shrink-0">
            <div className="flex h-10 w-10 items-center justify-center rounded-2xl bg-white/15 border border-white/25 text-white group-hover:bg-white/25 transition shrink-0">
              <Zap className="h-5 w-5 fill-current text-white" />
            </div>
            <div className="whitespace-nowrap">
              <span className="text-base sm:text-lg font-extrabold tracking-tight text-white flex items-center gap-2">
                Smart Grid Platform
                <span className="hidden sm:inline-block px-2 py-0.5 rounded-full text-[10px] font-bold bg-white/15 border border-white/25 text-[#E3F2FD]">
                  GridGuard
                </span>
              </span>
              <span className="block text-[10px] font-medium text-[#E3F2FD]/85 tracking-wider uppercase">
                Substation Asset Intelligence
              </span>
            </div>
          </Link>

          <nav className="hidden lg:flex items-center gap-6 text-xs font-bold text-[#E3F2FD] whitespace-nowrap">
            <a href="#features" className="hover:text-white transition-colors">
              Capabilities
            </a>
            <a href="#architecture" className="hover:text-white transition-colors">
              Architecture
            </a>
            <a href="#tech" className="hover:text-white transition-colors">
              Tech Stack
            </a>
            <a href="#team" className="hover:text-white transition-colors">
              Team &amp; Mentors
            </a>
          </nav>

          <div className="flex items-center gap-2.5 shrink-0">
            <Link
              href="/login"
              className="px-4 py-2 text-xs font-bold text-white hover:bg-white/15 rounded-xl transition border border-white/25 whitespace-nowrap"
            >
              Sign In
            </Link>
            <Link
              href="/signup"
              className="inline-flex items-center gap-1.5 px-4 py-2 text-xs font-extrabold text-[#0D47A1] rounded-xl bg-white hover:bg-[#E3F2FD] shadow-sm transition whitespace-nowrap"
            >
              <span>Sign Up</span>
              <ArrowRight className="h-3.5 w-3.5" />
            </Link>
          </div>
        </div>
      </header>

      {/* Edge-to-Edge Electric Blue Hero Section (Matching Mobile Login/Splash Aesthetics) */}
      <section className="relative pt-14 pb-28 overflow-hidden bg-gradient-to-b from-[#093170] via-[#0D47A1] to-[#1E88E5] text-white">
        {/* Transmission Tower Wireframes */}
        <svg
          aria-hidden="true"
          className="pointer-events-none absolute left-4 lg:left-16 bottom-6 h-64 w-64 text-white/10"
          viewBox="0 0 200 200"
          fill="none"
          stroke="currentColor"
          strokeWidth="1.8"
        >
          <path d="M100 18 L68 182 M100 18 L132 182 M52 62 L148 62 M40 106 L160 106 M76 132 L124 84 M124 132 L76 84" />
        </svg>
        <svg
          aria-hidden="true"
          className="pointer-events-none absolute right-4 lg:right-16 bottom-6 h-64 w-64 text-white/10"
          viewBox="0 0 200 200"
          fill="none"
          stroke="currentColor"
          strokeWidth="1.8"
        >
          <path d="M100 18 L68 182 M100 18 L132 182 M52 62 L148 62 M40 106 L160 106 M76 132 L124 84 M124 132 L76 84" />
        </svg>

        <div className="relative z-10 mx-auto max-w-7xl px-4 sm:px-6 lg:px-8">
          <div className="text-center max-w-3xl mx-auto">
            <div className="inline-flex items-center gap-2 px-4 py-1.5 rounded-full border border-white/25 bg-white/15 text-white text-xs font-semibold mb-6">
              <Wifi className="w-3.5 h-3.5 text-[#E3F2FD]" />
              <span>Next-Gen Power Grid Intelligence · Production Ready</span>
            </div>

            <h1 className="text-3xl sm:text-5xl font-extrabold tracking-tight text-white leading-[1.14]">
              Autonomous High-Voltage Grid Intelligence &amp; Telemetry
            </h1>

            <p className="mt-5 text-sm sm:text-base text-[#E3F2FD]/90 leading-relaxed font-normal max-w-2xl mx-auto">
              Continuous IoT telemetry streaming over TLS 1.3 &amp; mTLS, predictive ML transformer diagnostics, PostGIS spatial radar, grounded OEM AI manuals, and OWASP BOLA isolation.
            </p>

            <div className="mt-8 flex flex-wrap items-center justify-center gap-3.5">
              <Link
                href="/assets"
                className="inline-flex items-center gap-2 px-6 py-3.5 text-sm font-extrabold text-[#0D47A1] rounded-2xl bg-white hover:bg-[#E3F2FD] shadow-md transition"
              >
                <Layers className="w-4 h-4" />
                <span>Launch Asset Console</span>
              </Link>
              <Link
                href="/login"
                className="inline-flex items-center gap-2 px-6 py-3.5 text-sm font-bold text-white rounded-2xl bg-white/15 hover:bg-white/25 border border-white/30 transition"
              >
                <Lock className="w-4 h-4" />
                <span>Sign In</span>
              </Link>
              <Link
                href="/signup"
                className="inline-flex items-center gap-2 px-6 py-3.5 text-sm font-bold text-white/90 hover:text-white rounded-2xl border border-white/20 hover:bg-white/10 transition"
              >
                <span>Create Account</span>
              </Link>
            </div>
          </div>
        </div>
      </section>

      {/* Overlapping Dark Story Showcase Rising Out of Hero (Matching Screenshots 3-5 Dark Telemetry Look) */}
      <div className="relative z-20 -mt-16 mx-auto max-w-5xl px-4 sm:px-6 lg:px-8">
        <PlatformStoryAnimation />
      </div>

      {/* Capabilities Grid (Crisp White Cards on #F4F7FC Matching Screenshot 2) */}
      <section id="features" className="py-20">
        <div className="mx-auto max-w-7xl px-4 sm:px-6 lg:px-8">
          <div className="text-center max-w-3xl mx-auto">
            <span className="inline-flex items-center gap-1.5 px-3 py-1 rounded-full bg-[#E3F2FD] text-[#0D47A1] text-xs font-bold uppercase tracking-wider mb-3">
              Core Capabilities
            </span>
            <h2 className="text-3xl sm:text-4xl font-extrabold text-[#0D1B2A] tracking-tight">
              Eight Specialized Engineering Workstreams
            </h2>
            <p className="mt-3 text-sm sm:text-base text-[#546E7A] leading-relaxed">
              GridGuard bridges industrial SCADA automation and high-level artificial intelligence.
            </p>
          </div>

          <div className="mt-12 grid gap-5 sm:grid-cols-2 lg:grid-cols-4">
            {CAPABILITIES.map((c) => (
              <div
                key={c.name}
                className="group rounded-3xl border border-[#E6EDF5] bg-white p-6 shadow-[0_4px_16px_-4px_rgba(13,27,42,0.06)] hover:border-[#90CAF9] hover:-translate-y-0.5 transition-all"
              >
                <div className={`inline-flex items-center justify-center p-3 rounded-2xl border ${c.color}`}>
                  <c.icon className="h-5 w-5" />
                </div>
                <span className="mt-4 block font-mono text-[10px] font-bold text-[#546E7A] uppercase tracking-wider">
                  {c.badge}
                </span>
                <h3 className="mt-1 text-base font-extrabold text-[#0D1B2A] group-hover:text-[#1565C0] transition-colors">
                  {c.name}
                </h3>
                <p className="mt-2 text-xs leading-relaxed text-[#546E7A]">
                  {c.description}
                </p>
              </div>
            ))}
          </div>
        </div>
      </section>

      {/* Architecture Pipeline */}
      <section id="architecture" className="py-20 border-t border-[#E6EDF5] bg-white">
        <div className="mx-auto max-w-7xl px-4 sm:px-6 lg:px-8">
          <div className="text-center max-w-3xl mx-auto">
            <span className="inline-flex items-center gap-1.5 px-3 py-1 rounded-full bg-[#E3F2FD] text-[#0D47A1] text-xs font-bold uppercase tracking-wider mb-3">
              System Architecture
            </span>
            <h2 className="text-3xl sm:text-4xl font-extrabold text-[#0D1B2A] tracking-tight">
              Five-Stage Autonomous Data Journey
            </h2>
            <p className="mt-3 text-sm sm:text-base text-[#546E7A] leading-relaxed">
              From switchyard sensor ticks to grounded diagnostics and automated dispatch.
            </p>
          </div>

          <div className="mt-12 grid gap-5 md:grid-cols-5">
            {ARCHITECTURE_STEPS.map((s) => (
              <div
                key={s.step}
                className="rounded-3xl border border-[#E6EDF5] bg-[#F4F7FC] p-5 flex flex-col justify-between"
              >
                <div>
                  <div className="flex items-center justify-between">
                    <span className="text-2xl font-black font-mono text-[#1565C0]">
                      {s.step}
                    </span>
                    <div className="p-2.5 rounded-xl bg-[#E3F2FD] text-[#1565C0]">
                      <s.icon className="w-4 h-4" />
                    </div>
                  </div>
                  <h3 className="mt-4 text-sm font-extrabold text-[#0D1B2A]">
                    {s.title}
                  </h3>
                  <p className="mt-2 text-xs text-[#546E7A] leading-relaxed">
                    {s.body}
                  </p>
                </div>
              </div>
            ))}
          </div>
        </div>
      </section>

      {/* Technology Stack */}
      <section id="tech" className="py-16 border-t border-[#E6EDF5] bg-[#F4F7FC]">
        <div className="mx-auto max-w-7xl px-4 sm:px-6 lg:px-8 text-center">
          <span className="inline-flex items-center gap-1.5 px-3 py-1 rounded-full bg-[#E3F2FD] text-[#0D47A1] text-xs font-bold uppercase tracking-wider mb-3">
            Technology Stack &amp; Security Standards
          </span>
          <h2 className="text-2xl sm:text-3xl font-extrabold text-[#0D1B2A] tracking-tight">
            Enterprise Industrial Infrastructure
          </h2>
          <div className="mt-8 flex flex-wrap items-center justify-center gap-3 max-w-4xl mx-auto">
            {TECH_BADGES.map((b) => (
              <span
                key={b.label}
                className="inline-flex items-center gap-2 px-4 py-2.5 rounded-2xl border border-[#E6EDF5] bg-white text-xs font-bold text-[#0D1B2A] shadow-sm"
              >
                <CheckCircle2 className="w-4 h-4 text-[#2E7D32]" />
                <span>{b.label}</span>
                <span className="text-[10px] text-[#546E7A] font-mono font-normal">
                  ({b.category})
                </span>
              </span>
            ))}
          </div>
        </div>
      </section>

      {/* Team & Mentors Section */}
      <TeamSection id="team" />

      {/* Bottom Electric Blue CTA Banner */}
      <section className="py-16 bg-gradient-to-r from-[#093170] via-[#0D47A1] to-[#1E88E5] text-white">
        <div className="mx-auto max-w-4xl px-4 sm:px-6 text-center">
          <h2 className="text-2xl sm:text-4xl font-extrabold tracking-tight">
            Ready to Explore the SmartGrid Platform?
          </h2>
          <p className="mt-3 text-sm sm:text-base text-[#E3F2FD]/90 leading-relaxed max-w-2xl mx-auto">
            Inspect electrical assets, query the PostGIS spatial radar, verify live SCADA streams, or open OEM manual diagnostics.
          </p>
          <div className="mt-7 flex flex-wrap items-center justify-center gap-3.5">
            <Link
              href="/assets"
              className="inline-flex items-center gap-2 px-6 py-3 text-sm font-extrabold text-[#0D47A1] rounded-2xl bg-white hover:bg-[#E3F2FD] shadow-sm transition"
            >
              <Home className="w-4 h-4" />
              <span>Open Equipment Console</span>
            </Link>
            <Link
              href="/login"
              className="px-6 py-3 text-sm font-bold text-white rounded-2xl border border-white/30 bg-white/15 hover:bg-white/25 transition"
            >
              Sign In
            </Link>
          </div>
        </div>
      </section>

      {/* Clean White Footer */}
      <footer className="border-t border-[#E6EDF5] bg-white py-8">
        <div className="mx-auto max-w-7xl px-4 sm:px-6 lg:px-8 flex flex-wrap items-center justify-between gap-4 text-xs text-[#546E7A]">
          <div className="flex items-center gap-2">
            <Zap className="h-4 w-4 text-[#1565C0]" />
            <span className="font-bold text-[#0D1B2A]">SmartGrid · GridGuard Platform</span>
            <span>· All Rights Reserved © 2026</span>
          </div>
          <div>
            Graduation Project · Department of Artificial Intelligence · Supervised by Dr. Yasser Abdel Sattar &amp; Eng. Ahmed Gaber
          </div>
        </div>
      </footer>
    </div>
  );
}
