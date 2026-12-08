import {
  WhatsappProductInquiry,
  buildWhatsappInquiryMessage,
  buildWhatsappInquiryUrl,
  formatWhatsappDisplayNumber,
  sanitizeWhatsappNumber,
} from './whatsapp-link';

describe('whatsapp-link utils', () => {
  const sampleItem: WhatsappProductInquiry = {
    productName: 'Jean Clásico Índigo & Algodón',
    sku: 'JCI-IND-32',
    size: '32',
    color: 'Índigo',
    unitPricePab: 39.95,
    currency: 'PAB',
  };

  it('sanitizes and formats the Panama WhatsApp number', () => {
    expect(sanitizeWhatsappNumber('+507 6522-6428')).toBe('50765226428');
    expect(sanitizeWhatsappNumber('')).toBe('50765226428');
    expect(formatWhatsappDisplayNumber('50765226428')).toBe('+507 6522-6428');
  });

  it('builds a single-garment availability message with SKU, name, size, color and indicative price', () => {
    const message = buildWhatsappInquiryMessage(sampleItem);

    expect(message).toContain('Jean Clásico Índigo & Algodón');
    expect(message).toContain('SKU: JCI-IND-32');
    expect(message).toContain('Talla: 32');
    expect(message).toContain('Color: Índigo');
    expect(message).toContain('Precio indicativo: B/. 39.95');
    expect(message).toContain('sin reserva de stock ni pago en línea');
  });

  it('generates a valid percent-encoded wa.me/50765226428 URL', () => {
    const url = buildWhatsappInquiryUrl(sampleItem, '50765226428');

    expect(url.startsWith('https://wa.me/50765226428?text=')).toBeTrue();
    const encodedQuery = url.split('?text=')[1];
    expect(encodedQuery).not.toContain(' ');
    expect(encodedQuery).not.toContain('\n');
    expect(encodedQuery).toContain('%26'); // '&' in product name must be percent-encoded
    expect(decodeURIComponent(encodedQuery)).toBe(buildWhatsappInquiryMessage(sampleItem));
  });

  it('handles items without a confirmed price gracefully', () => {
    const unpriced: WhatsappProductInquiry = {
      ...sampleItem,
      unitPricePab: null,
    };
    const message = buildWhatsappInquiryMessage(unpriced);
    expect(message).toContain('Precio indicativo: Precio por confirmar');
  });
});
