"use client";

import { useEffect, useState, type ReactNode } from "react";
import { getAuthHeaders, refreshAccessToken } from "@/lib/auth";
import { API_URL } from "@/lib/api-client";

interface AuthenticatedThumbnailProps {
  src: string;
  alt: string;
  className?: string;
  fallback?: ReactNode;
}

export function AuthenticatedThumbnail({
  src,
  alt,
  className,
  fallback = null,
}: AuthenticatedThumbnailProps) {
  const [objectUrl, setObjectUrl] = useState<string | null>(null);

  useEffect(() => {
    setObjectUrl(null);
    if (!src) return;
    const resolvedSrc = src.startsWith("http") ? src : `${API_URL}${src}`;
    let active = true;
    let currentUrl: string | null = null;
    const controller = new AbortController();

    async function load() {
      try {
        let response = await fetch(resolvedSrc, {
          headers: getAuthHeaders(),
          signal: controller.signal,
        });
        if (response.status === 401) {
          const refreshed = await refreshAccessToken(API_URL);
          if (refreshed) {
            response = await fetch(resolvedSrc, {
              headers: getAuthHeaders(),
              signal: controller.signal,
            });
          }
        }
        if (!response.ok || !active) return;
        const blob = await response.blob();
        if (!active) return;
        currentUrl = URL.createObjectURL(blob);
        setObjectUrl(currentUrl);
      } catch {
        // Ignore abort/network errors and fall back
      }
    }

    load();
    return () => {
      active = false;
      controller.abort();
      if (currentUrl) URL.revokeObjectURL(currentUrl);
    };
  }, [src]);

  if (!objectUrl) {
    return <>{fallback}</>;
  }

  return (
    /* eslint-disable-next-line @next/next/no-img-element */
    <img src={objectUrl} alt={alt} className={className} decoding="async" />
  );
}
