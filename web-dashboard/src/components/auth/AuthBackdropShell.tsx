"use client";

import React from "react";
import Link from "next/link";
import { ArrowLeft, Lock, MapPin, Sparkles, Wifi, Zap } from "lucide-react";

interface AuthBackdropShellProps {
  badgeText?: string;
  heroTitle: string;
  heroHighlight?: string;
  heroSubtitle: string;
  children: React.ReactNode;
}

export function AuthBackdropShell({
  badgeText = "Online — Network Connected",
  heroTitle,
  heroHighlight = "Substation Intelligence",
  heroSubtitle,
  children,
}: AuthBackdropShellProps) {
  return (
    <div className="relative min-h-screen w-full overflow-x-hidden flex flex-col justify-between bg-[#070D17] text-[#0D1B2A]">
      {/* Full-Viewport Substation Background Image */}
      <div className="fixed inset-0 z-0 pointer-events-none select-none">
        <img
          src="/images/substation-bg.jpg"
          alt="High-voltage electrical substation at sunset"
          className="h-full w-full object-cover object-center scale-[1.01]"
        />
        {/* Balanced atmospheric gradient keeping sunset, towers, and illuminated switchgear vivid */}
        <div className="absolute inset-0 bg-gradient-to-r from-[#060D1A]/85 via-[#091529]/50 to-[#060D1A]/70" />
        <div className="absolute inset-0 bg-gradient-to-b from-[#060D1A]/70 via-transparent to-[#060D1A]/80" />
      </div>

      {/* Top Navigation Bar */}
      <header className="relative z-10 w-full max-w-7xl mx-auto px-5 sm:px-8 lg:px-10 pt-5 sm:pt-6 flex items-center justify-between gap-3">
        <Link
          href="/"
          className="inline-flex items-center gap-2.5 px-3.5 py-2 rounded-2xl bg-[#0B1424]/60 hover:bg-[#0B1424]/80 backdrop-blur-md border border-white/20 text-white transition group"
        >
          <div className="w-8 h-8 rounded-xl bg-gradient-to-br from-[#1565C0] to-[#1E88E5] flex items-center justify-center shadow-sm">
            <Zap className="w-4 h-4 fill-white text-white" />
          </div>
          <div className="leading-tight">
            <span className="block text-xs sm:text-sm font-extrabold tracking-tight">
              GridGuard
            </span>
            <span className="flex items-center gap-1 text-[10px] text-white/75 group-hover:text-white transition">
              <ArrowLeft className="w-2.5 h-2.5" />
              Platform Home
            </span>
          </div>
        </Link>

        <div className="inline-flex items-center gap-2 rounded-full bg-[#0B1424]/60 backdrop-blur-md border border-white/20 px-4 py-1.5 text-[11px] sm:text-xs font-semibold text-white shadow-sm">
          <Wifi className="w-3.5 h-3.5 text-[#81C784]" />
          <span>{badgeText}</span>
        </div>
      </header>

      {/* Main Full-Width Two-Column Stage */}
      <main className="relative z-10 w-full max-w-7xl mx-auto px-5 sm:px-8 lg:px-10 py-8 lg:py-10 flex-1 flex items-center">
        <div className="w-full grid grid-cols-1 lg:grid-cols-12 gap-8 lg:gap-12 items-center">
          {/* Left Hero Copy (Spacious framing over the golden-hour substation) */}
          <div className="lg:col-span-6 space-y-5 text-white text-center lg:text-left">
            <div className="inline-flex items-center gap-2 px-3.5 py-1.5 rounded-full bg-[#0B1424]/60 backdrop-blur-md border border-white/20 text-[11px] font-bold uppercase tracking-wider text-[#FDE68A]">
              <span>220kV / 33kV Field &amp; Control Portal</span>
            </div>

            <h1 className="text-3xl sm:text-4xl xl:text-5xl font-extrabold tracking-tight leading-[1.13] drop-shadow-[0_4px_20px_rgba(0,0,0,0.6)]">
              {heroTitle}{" "}
              <span className="text-[#90CAF9] block sm:inline">
                {heroHighlight}
              </span>
            </h1>

            <p className="text-sm sm:text-base text-white/90 leading-relaxed max-w-xl mx-auto lg:mx-0 drop-shadow-[0_2px_10px_rgba(0,0,0,0.65)]">
              {heroSubtitle}
            </p>

            {/* Compact Glass Capability Chips (Desktop-focused to keep mobile airy) */}
            <div className="hidden sm:grid grid-cols-3 gap-3 pt-2 max-w-xl mx-auto lg:mx-0">
              <div className="p-3 rounded-2xl bg-[#0B1424]/60 backdrop-blur-md border border-white/15 text-left space-y-1">
                <Sparkles className="w-4 h-4 text-[#FDE68A]" />
                <div className="text-xs font-bold text-white">AI Assistant</div>
                <div className="text-[10px] text-white/75">
                  Verified OEM citations
                </div>
              </div>
              <div className="p-3 rounded-2xl bg-[#0B1424]/60 backdrop-blur-md border border-white/15 text-left space-y-1">
                <MapPin className="w-4 h-4 text-[#90CAF9]" />
                <div className="text-xs font-bold text-white">PostGIS GIS</div>
                <div className="text-[10px] text-white/75">
                  Live spatial telemetry
                </div>
              </div>
              <div className="p-3 rounded-2xl bg-[#0B1424]/60 backdrop-blur-md border border-white/15 text-left space-y-1">
                <Lock className="w-4 h-4 text-[#81C784]" />
                <div className="text-xs font-bold text-white">BOLA Guard</div>
                <div className="text-[10px] text-white/75">
                  Tenant-isolated vault
                </div>
              </div>
            </div>
          </div>

          {/* Right Frosted Glass Auth Card */}
          <div className="lg:col-span-6 flex justify-center lg:justify-end">
            <div className="w-full max-w-[470px] rounded-[28px] bg-white/95 backdrop-blur-xl border border-white/60 px-6 py-8 sm:p-10 shadow-[0_28px_80px_-12px_rgba(0,0,0,0.7)]">
              {children}
            </div>
          </div>
        </div>
      </main>

      {/* Subtle Bottom Attribution Strip */}
      <footer className="relative z-10 w-full max-w-7xl mx-auto px-5 sm:px-8 lg:px-10 pb-5 text-center lg:text-left text-[11px] text-white/75">
        Smart Grid Asset Platform · Secure SCADA Telemetry &amp; AI Diagnostics
      </footer>
    </div>
  );
}
