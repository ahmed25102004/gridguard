import React from "react";
import { Shield, Sparkles, Cpu, Award } from "lucide-react";

export interface TeamMember {
  name: string;
  role: string;
  focus: string;
  contribution: string;
  initials: string;
  category: "leadership" | "engineering";
  badgeStyle: string;
}

export const SUPERVISORS: TeamMember[] = [
  {
    name: "Dr. Yasser Abdel Sattar",
    role: "Project Director & Academic Supervisor",
    focus: "Academic Direction & Smart Grid Standards",
    contribution:
      "Provided strategic academic direction, power systems engineering guidelines, research methodology supervision, and architectural governance for the smart grid asset reliability platform.",
    initials: "YS",
    category: "leadership",
    badgeStyle: "bg-[#FFF8E1] text-[#E65100] border-[#FFCC80]",
  },
  {
    name: "Eng. Ahmed Gaber",
    role: "Technical Advisor & Project Mentor",
    focus: "Systems Architecture & Agile Delivery",
    contribution:
      "Provided end-to-end technical mentorship, sprint roadmap planning, system architecture reviews, hardware-software integration standards, and industry-grade engineering guidance across all project lanes.",
    initials: "AG",
    category: "leadership",
    badgeStyle: "bg-[#E3F2FD] text-[#0D47A1] border-[#90CAF9]",
  },
];

export const ENGINEERS: TeamMember[] = [
  {
    name: "Ahmed Mousa",
    role: "AI Engineer",
    focus: "Predictive ML & RAG Diagnostics",
    contribution:
      "Architected and trained tabular ML models (CatBoost/XGBoost) for transformer health indexing and RUL forecasting, alongside the hybrid vector RAG engine for automated OEM technical manual retrieval.",
    initials: "AM",
    category: "engineering",
    badgeStyle: "bg-[#EDE7F6] text-[#4527A0] border-[#B39DDB]",
  },
  {
    name: "Mohamed Salah",
    role: "Mobile Application Engineer",
    focus: "Field Operations & Telemetry",
    contribution:
      "Engineered the offline-first mobile application for field engineers, featuring real-time MQTT telemetry streaming, interactive substation GIS radar, work order dispatching, and camera scanning.",
    initials: "MS",
    category: "engineering",
    badgeStyle: "bg-[#E8F5E9] text-[#2E7D32] border-[#A5D6A7]",
  },
  {
    name: "Abdullah Ashraf",
    role: "Cybersecurity & DevSecOps Engineer",
    focus: "CI/CD Security, SAST & Telemetry Simulation",
    contribution:
      "Developed the automated Bandit SAST security gate in GitHub Actions, containerized Python IoT telemetry simulator replaying smart grid sensor data with burst fault injection, and container health audits.",
    initials: "AA",
    category: "engineering",
    badgeStyle: "bg-[#E3F2FD] text-[#1565C0] border-[#90CAF9]",
  },
  {
    name: "Mohamed Talaat",
    role: "Cybersecurity Engineer (IoT & Network Security)",
    focus: "MQTT TLS 1.3, mTLS & Topic ACL",
    contribution:
      "Configured the EMQX telemetry broker with TLS 1.3 encryption on port 8883, OpenSSL PKI infrastructure for mutual TLS (mTLS), strict dynamic Topic ACL rules (${username} isolation), and automated handshake test suites.",
    initials: "MT",
    category: "engineering",
    badgeStyle: "bg-[#FFEBEE] text-[#C62828] border-[#EF9A9A]",
  },
  {
    name: "Aboelwafa Yasser",
    role: "Cybersecurity Engineer (AppSec, IAM & API Testing)",
    focus: "Substation Tenant Scoping & OWASP BOLA",
    contribution:
      "Engineered the Substation Tenant Scoping Middleware enforcing OWASP API1:2023 BOLA protection, server-side JWT claims extraction, fail-closed SQLAlchemy tenant filters, and automated isolation unit test suites.",
    initials: "AY",
    category: "engineering",
    badgeStyle: "bg-[#E0F2F1] text-[#00695C] border-[#80CBC4]",
  },
];

export function TeamSection({ id = "team" }: { id?: string }) {
  return (
    <section id={id} className="relative py-20 border-t border-[#E6EDF5] bg-white">
      <div className="relative mx-auto max-w-7xl px-4 sm:px-6 lg:px-8">
        <div className="max-w-3xl mx-auto text-center">
          <div className="inline-flex items-center gap-2 px-3.5 py-1 rounded-full bg-[#E3F2FD] text-[#0D47A1] text-xs font-bold uppercase tracking-wider mb-3">
            <Sparkles className="w-3.5 h-3.5" />
            <span>Project Leadership &amp; Engineering Team</span>
          </div>
          <h2 className="text-3xl sm:text-4xl font-extrabold tracking-tight text-[#0D1B2A]">
            Built by Specialists in AI, Mobile &amp; Cybersecurity
          </h2>
          <p className="mt-3 text-sm sm:text-base text-[#546E7A] leading-relaxed">
            Every layer of GridGuard — from IoT sensor telemetry and broker hardening to predictive machine learning, spatial GIS, and BOLA isolation — was engineered by this team.
          </p>
        </div>

        {/* Supervisors & Mentors */}
        <div className="mt-14">
          <div className="flex items-center gap-2.5 mb-5">
            <div className="w-8 h-8 rounded-xl bg-[#FFF8E1] text-[#E65100] flex items-center justify-center">
              <Award className="w-4 h-4" />
            </div>
            <h3 className="text-lg font-extrabold text-[#0D1B2A] tracking-tight">
              Academic Supervision &amp; Technical Mentorship
            </h3>
          </div>

          <div className="grid gap-5 md:grid-cols-2">
            {SUPERVISORS.map((m) => (
              <div
                key={m.name}
                className="rounded-3xl border border-[#E6EDF5] bg-[#F4F7FC] p-7 shadow-[0_4px_16px_-4px_rgba(13,27,42,0.06)] hover:border-[#90CAF9] transition-all"
              >
                <div className="flex items-center gap-4">
                  <div className="flex h-14 w-14 shrink-0 items-center justify-center rounded-2xl bg-gradient-to-br from-[#0D47A1] to-[#1E88E5] text-lg font-extrabold text-white shadow-sm">
                    {m.initials}
                  </div>
                  <div>
                    <span className={`inline-block px-2.5 py-0.5 rounded-full text-[10px] font-bold uppercase tracking-wider border mb-1 ${m.badgeStyle}`}>
                      Project Leadership
                    </span>
                    <h4 className="text-lg font-extrabold text-[#0D1B2A]">
                      {m.name}
                    </h4>
                    <p className="text-xs font-semibold text-[#546E7A]">{m.role}</p>
                  </div>
                </div>

                <p className="mt-4 text-xs sm:text-sm leading-relaxed text-[#546E7A]">
                  {m.contribution}
                </p>

                <div className="mt-5 pt-4 border-t border-[#E6EDF5] flex flex-wrap items-center justify-between gap-2 text-xs">
                  <span className="inline-flex items-center gap-1.5 px-3 py-1 rounded-xl border border-[#D0DCE8] bg-white text-[#0D47A1] font-bold">
                    <Cpu className="w-3.5 h-3.5 text-[#1565C0]" />
                    {m.focus}
                  </span>
                  <span className="text-[#546E7A] text-[11px] font-semibold">
                    Faculty of Computers &amp; AI
                  </span>
                </div>
              </div>
            ))}
          </div>
        </div>

        {/* Core Engineering Team */}
        <div className="mt-14">
          <div className="flex items-center gap-2.5 mb-5">
            <div className="w-8 h-8 rounded-xl bg-[#E3F2FD] text-[#1565C0] flex items-center justify-center">
              <Shield className="w-4 h-4" />
            </div>
            <h3 className="text-lg font-extrabold text-[#0D1B2A] tracking-tight">
              Core Engineering Team
            </h3>
          </div>

          <div className="grid gap-5 sm:grid-cols-2 lg:grid-cols-3">
            {ENGINEERS.map((m) => (
              <div
                key={m.name}
                className="rounded-3xl border border-[#E6EDF5] bg-white p-6 shadow-[0_4px_16px_-4px_rgba(13,27,42,0.06)] hover:border-[#90CAF9] hover:-translate-y-0.5 transition-all flex flex-col justify-between"
              >
                <div>
                  <div className="flex items-center gap-3.5">
                    <div className="flex h-12 w-12 shrink-0 items-center justify-center rounded-2xl bg-[#E3F2FD] text-[#0D47A1] font-extrabold text-sm">
                      {m.initials}
                    </div>
                    <div className="min-w-0 flex-1">
                      <h4 className="text-base font-extrabold text-[#0D1B2A] truncate">
                        {m.name}
                      </h4>
                      <p className="text-xs font-bold text-[#1565C0] truncate mt-0.5">
                        {m.role}
                      </p>
                    </div>
                  </div>

                  <p className="mt-4 text-xs sm:text-sm leading-relaxed text-[#546E7A]">
                    {m.contribution}
                  </p>
                </div>

                <div className="mt-5 pt-4 border-t border-[#EEF3FA] flex items-center">
                  <span className={`inline-block px-2.5 py-1 rounded-xl text-[11px] font-bold border ${m.badgeStyle}`}>
                    {m.focus}
                  </span>
                </div>
              </div>
            ))}

            {/* Academic Credit Card */}
            <div className="rounded-3xl border border-[#90CAF9] bg-[#E3F2FD]/60 p-6 flex flex-col justify-between">
              <div>
                <div className="flex items-center gap-3">
                  <div className="flex h-12 w-12 items-center justify-center rounded-2xl bg-[#1565C0] text-white">
                    <Award className="w-6 h-6" />
                  </div>
                  <div>
                    <span className="text-[10px] font-bold uppercase tracking-widest text-[#1565C0]">
                      Graduation Project
                    </span>
                    <h4 className="text-base font-extrabold text-[#0D1B2A]">Department of AI</h4>
                  </div>
                </div>
                <p className="mt-4 text-xs sm:text-sm text-[#546E7A] leading-relaxed">
                  Comprehensive graduation project uniting enterprise AI, high-voltage IoT security, and automated smart grid asset management.
                </p>
              </div>

              <div className="mt-5 pt-4 border-t border-[#90CAF9]/50 flex items-center justify-between text-xs font-bold text-[#0D47A1]">
                <span>Faculty of Computers &amp; AI</span>
                <span>Class of 2026</span>
              </div>
            </div>
          </div>
        </div>
      </div>
    </section>
  );
}
