export interface LicensedPhoto {
  id: string;
  url: string;
  alt: string;
  author: string;
  license: string;
  sourceUrl: string;
}

function buildLocalDenimSvg(
  width: number,
  height: number,
  label: string,
  motif: 'jeans' | 'jacket' | 'shirt' | 'shorts' | 'hero'
): string {
  const motifPath =
    motif === 'jacket'
      ? `<g fill="rgba(255,255,255,0.03)" stroke="#f8f4ee" stroke-width="3" stroke-linecap="round" stroke-linejoin="round">
           <path d="M292 142 L352 118 L400 148 L448 118 L508 142 L572 342 L520 356 L494 252 L494 468 L306 468 L306 252 L280 356 L228 342 Z"/>
           <path d="M352 118 L374 166 L400 148 L426 166 L448 118" fill="none"/>
           <line x1="400" y1="148" x2="400" y2="468"/>
           <rect x="330" y="216" width="44" height="52" rx="4" fill="none"/>
           <line x1="330" y1="232" x2="374" y2="232"/>
           <rect x="426" y="216" width="44" height="52" rx="4" fill="none"/>
           <line x1="426" y1="232" x2="470" y2="232"/>
         </g>`
      : motif === 'shirt'
        ? `<g fill="rgba(255,255,255,0.03)" stroke="#f8f4ee" stroke-width="3" stroke-linecap="round" stroke-linejoin="round">
             <path d="M294 146 L354 120 L400 146 L446 120 L506 146 L562 292 L506 312 L486 244 L486 468 L314 468 L314 244 L294 312 L238 292 Z"/>
             <path d="M354 120 L378 164 L400 146 L422 164 L446 120" fill="none"/>
             <line x1="400" y1="146" x2="400" y2="468" stroke-dasharray="6 8"/>
           </g>`
        : motif === 'shorts'
          ? `<g fill="rgba(255,255,255,0.03)" stroke="#f8f4ee" stroke-width="3" stroke-linecap="round" stroke-linejoin="round">
               <path d="M298 156 L502 156 L528 396 L420 396 L400 290 L380 396 L272 396 Z"/>
               <line x1="298" y1="188" x2="502" y2="188"/>
               <line x1="400" y1="156" x2="400" y2="275"/>
               <circle cx="400" cy="172" r="4" fill="#f8f4ee"/>
               <line x1="276" y1="376" x2="383" y2="376"/>
               <line x1="417" y1="376" x2="524" y2="376"/>
             </g>`
          : motif === 'hero'
            ? `<g fill="rgba(255,255,255,0.04)" stroke="#f8f4ee" stroke-width="3.5" stroke-linecap="round" stroke-linejoin="round">
                 <path d="M480 120 L600 80 L720 120" fill="none" stroke="#b85a34" stroke-width="6"/>
                 <path d="M475 185 L725 185 L750 610 L632 610 L600 365 L568 610 L450 610 Z"/>
                 <line x1="475" y1="224" x2="725" y2="224"/>
                 <line x1="600" y1="185" x2="600" y2="345"/>
                 <circle cx="600" cy="204" r="5" fill="#b85a34" stroke="none"/>
               </g>`
            : `<g fill="rgba(255,255,255,0.03)" stroke="#f8f4ee" stroke-width="3" stroke-linecap="round" stroke-linejoin="round">
                 <path d="M312 108 L488 108 L514 488 L424 488 L400 278 L376 488 L286 488 Z"/>
                 <line x1="312" y1="140" x2="488" y2="140"/>
                 <line x1="400" y1="108" x2="400" y2="256"/>
                 <circle cx="400" cy="124" r="4" fill="#f8f4ee"/>
                 <line x1="288" y1="468" x2="378" y2="468"/>
                 <line x1="422" y1="468" x2="512" y2="468"/>
               </g>`;

  const svg = `<svg xmlns="http://www.w3.org/2000/svg" width="${width}" height="${height}" viewBox="0 0 ${width} ${height}" role="img" aria-label="${label}">
  <defs>
    <linearGradient id="g" x1="0" y1="0" x2="0" y2="1">
      <stop offset="0%" stop-color="#193354"/>
      <stop offset="100%" stop-color="#122642"/>
    </linearGradient>
  </defs>
  <rect width="${width}" height="${height}" fill="url(#g)"/>
  ${motifPath}
</svg>`;

  return `data:image/svg+xml;charset=utf-8,${encodeURIComponent(svg)}`;
}

/**
 * Local lightweight SVG placeholders in brand palette (zero external network requests).
 */
export const HERO_PHOTO: LicensedPhoto = {
  id: 'hero-denim',
  url: buildLocalDenimSvg(1200, 750, 'Colección Denim', 'hero'),
  alt: 'Colección de jeans y prendas denim en tonos índigo',
  author: 'La Casa del Jean',
  license: 'Ilustración SVG local',
  sourceUrl: '/catalogo',
};

export const PLACEHOLDER_PHOTOS: LicensedPhoto[] = [
  {
    id: 'jeans-indigo',
    url: buildLocalDenimSvg(800, 600, 'Jeans Índigo', 'jeans'),
    alt: 'Jean clásico índigo',
    author: 'La Casa del Jean',
    license: 'Ilustración SVG local',
    sourceUrl: '/catalogo',
  },
  {
    id: 'damas-denim',
    url: buildLocalDenimSvg(800, 600, 'Denim Dama', 'jeans'),
    alt: 'Jean tiro alto slim',
    author: 'La Casa del Jean',
    license: 'Ilustración SVG local',
    sourceUrl: '/catalogo',
  },
  {
    id: 'chaqueta-denim',
    url: buildLocalDenimSvg(800, 600, 'Chaqueta Denim', 'jacket'),
    alt: 'Chaqueta denim tradicional azul índigo',
    author: 'La Casa del Jean',
    license: 'Ilustración SVG local',
    sourceUrl: '/catalogo',
  },
  {
    id: 'caballeros-camisa',
    url: buildLocalDenimSvg(800, 600, 'Denim Caballero', 'shirt'),
    alt: 'Vestuario denim para caballero',
    author: 'La Casa del Jean',
    license: 'Ilustración SVG local',
    sourceUrl: '/catalogo',
  },
  {
    id: 'damas-editorial',
    url: buildLocalDenimSvg(800, 600, 'Corte Moderno', 'jeans'),
    alt: 'Prenda denim femenina de corte moderno',
    author: 'La Casa del Jean',
    license: 'Ilustración SVG local',
    sourceUrl: '/catalogo',
  },
  {
    id: 'basicos-polo',
    url: buildLocalDenimSvg(800, 600, 'Shorts y Faldas', 'shorts'),
    alt: 'Prendas frescas de mezclilla',
    author: 'La Casa del Jean',
    license: 'Ilustración SVG local',
    sourceUrl: '/catalogo',
  },
  {
    id: 'familia-ninos',
    url: buildLocalDenimSvg(800, 600, 'Vestuario Casual', 'shirt'),
    alt: 'Vestuario casual denim',
    author: 'La Casa del Jean',
    license: 'Ilustración SVG local',
    sourceUrl: '/catalogo',
  },
];

function hashKey(key: string): number {
  let hash = 0;
  for (let i = 0; i < key.length; i += 1) {
    hash = (hash * 31 + key.charCodeAt(i)) >>> 0;
  }
  return hash;
}

export function getPlaceholderPhoto(key: string): LicensedPhoto {
  const normalized = key.toLowerCase();
  if (normalized.includes('dama') || normalized.includes('mujer')) {
    return PLACEHOLDER_PHOTOS[4];
  }
  if (normalized.includes('caballero') || normalized.includes('hombre') || normalized.includes('camisa')) {
    return PLACEHOLDER_PHOTOS[3];
  }
  if (normalized.includes('chaqueta') || normalized.includes('jacket')) {
    return PLACEHOLDER_PHOTOS[2];
  }
  if (normalized.includes('short') || normalized.includes('falda') || normalized.includes('basico') || normalized.includes('polo')) {
    return PLACEHOLDER_PHOTOS[5];
  }
  if (normalized.includes('nino') || normalized.includes('niño') || normalized.includes('familia')) {
    return PLACEHOLDER_PHOTOS[6];
  }
  if (normalized.includes('slim') || normalized.includes('jean')) {
    return PLACEHOLDER_PHOTOS[0];
  }
  return PLACEHOLDER_PHOTOS[hashKey(normalized) % PLACEHOLDER_PHOTOS.length];
}

function isSafeRelativeStoragePath(rawPath: string): boolean {
  if (!rawPath || rawPath.startsWith('/') || rawPath.startsWith('\\')) {
    return false;
  }
  if (rawPath.includes('\\') || rawPath.includes(':')) {
    return false;
  }
  const segments = rawPath.split('/');
  return segments.every(
    (segment) =>
      segment.length > 0 &&
      segment !== '.' &&
      segment !== '..' &&
      !/[\u0000-\u001F\u007F]/.test(segment)
  );
}

export function resolveCatalogImageUrl(
  storagePath: string | null | undefined,
  fallbackKey: string
): string {
  const trimmed = storagePath?.trim();
  if (!trimmed) {
    return getPlaceholderPhoto(fallbackKey).url;
  }

  if (trimmed.startsWith('http://') || trimmed.startsWith('https://')) {
    return trimmed;
  }

  if (isSafeRelativeStoragePath(trimmed)) {
    return `/media/${trimmed}`;
  }

  return getPlaceholderPhoto(fallbackKey).url;
}
