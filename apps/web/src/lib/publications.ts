import type { CollectionEntry } from "astro:content";

type DatedPublication = {
  id: string;
  data: {
    dateISO: string;
    dateTimeISO?: string;
    draft?: boolean;
    newsId?: string;
    reportId?: string;
  };
};

type PublicationMedia = {
  src: string;
  type?: "image" | "video";
  poster?: string;
  alt?: string;
};

export const publicationId = (id: string) => id.replace(/\/index$/, "");

// Dates in the content are calendar dates in Kyiv, independent of the build host.
export function kyivCalendarDate(now = new Date()): string {
  const parts = new Intl.DateTimeFormat("en", {
    timeZone: "Europe/Kyiv",
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
  }).formatToParts(now);
  const value = (type: string) => parts.find((part) => part.type === type)?.value;
  return `${value("year")}-${value("month")}-${value("day")}`;
}

function validCalendarDate(date: string): boolean {
  if (!/^\d{4}-\d{2}-\d{2}$/.test(date)) return false;
  const parsed = new Date(`${date}T00:00:00Z`);
  return Number.isFinite(parsed.getTime()) && parsed.toISOString().slice(0, 10) === date;
}

const publicationTime = (dateTime?: string) => {
  const timestamp = dateTime ? Date.parse(dateTime) : NaN;
  return Number.isFinite(timestamp) ? timestamp : 0;
};

export function publishedPublications<T extends DatedPublication>(
  entries: T[],
  today = kyivCalendarDate(),
): T[] {
  return entries
    .filter(({ data }) => data.draft !== true && !data.newsId && !data.reportId &&
      validCalendarDate(data.dateISO) && data.dateISO <= today)
    .sort((a, b) => b.data.dateISO.localeCompare(a.data.dateISO) ||
      publicationTime(b.data.dateTimeISO) - publicationTime(a.data.dateTimeISO) ||
      publicationId(a.id).localeCompare(publicationId(b.id)));
}

export function publicationCover(media: PublicationMedia[] = []) {
  for (const item of media) {
    const src = item.type === "video" ? item.poster : item.src;
    if (src) return { src, alt: item.alt || "" };
  }
  return null;
}

export function publicationDateLabel(date: string, locale: string): string {
  const parsed = new Date(`${date}T00:00:00Z`);
  if (!Number.isFinite(parsed.getTime())) return date;
  return new Intl.DateTimeFormat(locale, {
    timeZone: "UTC",
    day: "numeric",
    month: "long",
    year: "numeric",
  }).format(parsed);
}

// Retain legacy English fallbacks in one place so list and home cards agree.
const newsTranslations: Record<string, {
  title?: string;
  excerpt?: string;
  imgAlt?: string;
  sourceLabel?: string;
}> = {
  "2026-06-14-solomianskyi-charity-fair": {
    title: "AVKU joined a charity fair supporting the Svoboda battalion",
    excerpt: "A charity fair was held in Vidradnyi Park, with proceeds going toward FPV drones for the Svoboda battalion of the Rubizh National Guard brigade.",
    imgAlt: "Participants of the charity fair in Vidradnyi Park with an FPV drone",
    sourceLabel: "Bohdan Kolodiy on Facebook",
  },
  "2026-05-15-34-marine-brigade-ecoflow": {
    title: "EcoFlow delivered for the 34th Separate Marine Brigade",
    excerpt: "A high-capacity EcoFlow charging station was delivered to the mortar battalion of the 34th Separate Marine Brigade for uninterrupted work and communications.",
    imgAlt: "EcoFlow charging station delivered for the 34th Separate Marine Brigade",
    sourceLabel: "AVKU website",
  },
  "2026-02-12-kharkiv-16-corps-5201": {
    title: "Support for defenders in Kharkiv region: aid for the 16th Army Corps, military unit 5201",
    excerpt: "A generator, FPV drones, camouflage nets, and other essentials were delivered to the 16th Army Corps, military unit 5201.",
    imgAlt: "Aid delivery to the 16th Army Corps, military unit 5201, Kharkiv region",
    sourceLabel: "AVKU website",
  },
};

export function newsPublications(entries: CollectionEntry<"news">[], today = kyivCalendarDate()) {
  return publishedPublications(entries, today).map((entry) => {
    const id = publicationId(entry.id);
    const data = entry.data;
    const tr = newsTranslations[id] || {};
    const cover = publicationCover(data.media);
    return {
      ...data,
      entry,
      id,
      titleEn: data.titleEn || tr.title || data.title,
      excerptEn: data.excerptEn || tr.excerpt || data.excerpt,
      dateLabel: publicationDateLabel(data.dateISO, "uk-UA"),
      dateLabelEn: publicationDateLabel(data.dateISO, "en"),
      img: data.img || cover?.src || "",
      imgAlt: data.imgAlt || cover?.alt || data.title,
      imgAltEn: data.imgAltEn || tr.imgAlt || data.titleEn || tr.title || data.imgAlt || cover?.alt || data.title,
      sourceLabel: data.sourceLabel || "Сайт АВКУ",
      sourceLabelEn: data.sourceLabelEn || tr.sourceLabel || "AVKU website",
    };
  });
}
