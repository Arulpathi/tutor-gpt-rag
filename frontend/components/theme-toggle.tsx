"use client";

import React, { useEffect, useState } from "react";
import { Moon, Sun } from "lucide-react";
import { Button } from "./ui/primitives";

type Scheme = "light" | "dark";

function resolveCurrentScheme(): Scheme {
  if (typeof document === "undefined") return "light";
  const meta = document.querySelector('meta[name="color-scheme"]')?.getAttribute("content");
  if (meta === "dark" || meta === "light") return meta;
  return window.matchMedia?.("(prefers-color-scheme: dark)").matches ? "dark" : "light";
}

export function ThemeToggle() {
  const [scheme, setScheme] = useState<Scheme>("light");

  useEffect(() => {
    setScheme(resolveCurrentScheme());
    const onStorage = (e: StorageEvent) => {
      if (e.key === "tutorgpt-theme") {
        setScheme(resolveCurrentScheme());
      }
    };
    window.addEventListener("storage", onStorage);
    return () => window.removeEventListener("storage", onStorage);
  }, []);

  const toggle = () => {
    const sysDark = window.matchMedia?.("(prefers-color-scheme: dark)").matches ?? false;
    const systemDefault: Scheme = sysDark ? "dark" : "light";
    const target: Scheme = scheme === "dark" ? "light" : "dark";
    const meta = document.querySelector('meta[name="color-scheme"]');
    try {
      if (target === systemDefault) {
        localStorage.removeItem("tutorgpt-theme");
        meta?.setAttribute("content", "light dark");
      } else {
        localStorage.setItem("tutorgpt-theme", target);
        meta?.setAttribute("content", target);
      }
    } catch {
      meta?.setAttribute("content", target);
    }
    setScheme(target);
  };

  return (
    <Button
      variant="ghost"
      size="sm"
      onClick={toggle}
      aria-label={scheme === "dark" ? "Switch to light theme" : "Switch to dark theme"}
      title={scheme === "dark" ? "Switch to light theme" : "Switch to dark theme"}
    >
      {scheme === "dark" ? <Sun className="h-4 w-4" aria-hidden="true" /> : <Moon className="h-4 w-4" aria-hidden="true" />}
      <span className="sr-only sm:not-sr-only sm:text-xs">
        {scheme === "dark" ? "Light" : "Dark"}
      </span>
    </Button>
  );
}
