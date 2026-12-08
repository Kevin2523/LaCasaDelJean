import { formatPab } from './format-pab';

export const DEFAULT_WHATSAPP_NUMBER = '50765226428';

export interface WhatsappProductInquiry {
  productName: string;
  sku: string;
  size: string;
  color?: string;
  unitPricePab: number | null;
  currency: string;
}

export function sanitizeWhatsappNumber(phoneNumber: string | null | undefined): string {
  const digits = (phoneNumber ?? '').replace(/\D+/g, '');
  return digits || DEFAULT_WHATSAPP_NUMBER;
}

export function formatWhatsappDisplayNumber(phoneNumber: string | null | undefined): string {
  const digits = sanitizeWhatsappNumber(phoneNumber);
  if (digits.length === 11 && digits.startsWith('507')) {
    return `+${digits.slice(0, 3)} ${digits.slice(3, 7)}-${digits.slice(7)}`;
  }
  return `+${digits}`;
}

export function buildWhatsappInquiryMessage(item: WhatsappProductInquiry | null): string {
  if (!item) {
    return 'Hola La Casa del Jean, quisiera consultar disponibilidad de prendas del catálogo.';
  }

  const priceLabel =
    item.unitPricePab !== null && Number.isFinite(item.unitPricePab)
      ? formatPab(item.unitPricePab, item.currency)
      : 'Precio por confirmar';

  const details = [
    `SKU: ${item.sku}`,
    `Talla: ${item.size}`,
    item.color ? `Color: ${item.color}` : null,
    `Precio indicativo: ${priceLabel}`,
  ].filter(Boolean);

  return [
    'Hola La Casa del Jean, quisiera consultar disponibilidad de esta prenda:',
    '',
    `- ${item.productName} | ${details.join(' | ')}`,
    '',
    'Nota: Esta es una consulta de disponibilidad, sin reserva de stock ni pago en línea.',
  ].join('\n');
}

export function buildWhatsappInquiryUrl(
  item: WhatsappProductInquiry | null,
  phoneNumber: string | null | undefined = DEFAULT_WHATSAPP_NUMBER
): string {
  const sanitized = sanitizeWhatsappNumber(phoneNumber);
  const message = buildWhatsappInquiryMessage(item);
  return `https://wa.me/${sanitized}?text=${encodeURIComponent(message)}`;
}
