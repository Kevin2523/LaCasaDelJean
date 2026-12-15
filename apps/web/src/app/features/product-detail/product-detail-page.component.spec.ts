import { TestBed } from '@angular/core/testing';
import { ActivatedRoute, convertToParamMap, provideRouter } from '@angular/router';
import { of } from 'rxjs';
import { WHATSAPP_NUMBER } from '../../core/config/api-config';
import { ProductDetail } from '../../core/models/catalog.models';
import { CatalogApiService } from '../../core/services/catalog-api.service';
import { ProductDetailPageComponent } from './product-detail-page.component';

describe('ProductDetailPageComponent (direct WhatsApp inquiry)', () => {
  const mockProduct: ProductDetail = {
    id: 'prod-1',
    category_id: 'cat-1',
    category: {
      id: 'cat-1',
      name: 'Jeans',
      slug: 'jeans',
      description: null,
      parent_id: null,
      display_order: 1,
      is_active: true,
      created_at: '2026-01-01T00:00:00Z',
      updated_at: '2026-01-01T00:00:00Z',
    },
    sku: 'JCI-BASE',
    name: 'Jean Clásico Índigo',
    slug: 'jean-clasico-indigo',
    description: 'Corte recto clásico.',
    publication_status: 'published',
    published_at: '2026-01-01T00:00:00Z',
    current_price: {
      id: 'pr-1',
      product_id: 'prod-1',
      variant_id: null,
      amount_pab: '39.95',
      compare_at_pab: null,
      currency: 'PAB',
      is_current: true,
      valid_from: '2026-01-01T00:00:00Z',
      valid_to: null,
      created_at: '2026-01-01T00:00:00Z',
    },
    variants: [
      {
        id: 'var-30',
        product_id: 'prod-1',
        sku: 'JCI-IND-30',
        size: '30',
        color: 'Índigo',
        color_hex: '#162d4c',
        barcode: null,
        publication_status: 'published',
        current_price: null,
        stock: {
          quantity: 5,
          reserved_quantity: 0,
          available_quantity: 5,
          in_stock: true,
          version: 1,
          updated_at: '2026-01-01T00:00:00Z',
        },
        created_at: '2026-01-01T00:00:00Z',
        updated_at: '2026-01-01T00:00:00Z',
      },
      {
        id: 'var-32',
        product_id: 'prod-1',
        sku: 'JCI-IND-32',
        size: '32',
        color: 'Índigo',
        color_hex: '#162d4c',
        barcode: null,
        publication_status: 'published',
        current_price: null,
        stock: {
          quantity: 4,
          reserved_quantity: 0,
          available_quantity: 4,
          in_stock: true,
          version: 1,
          updated_at: '2026-01-01T00:00:00Z',
        },
        created_at: '2026-01-01T00:00:00Z',
        updated_at: '2026-01-01T00:00:00Z',
      },
    ],
    images: [],
    created_at: '2026-01-01T00:00:00Z',
    updated_at: '2026-01-01T00:00:00Z',
  };

  beforeEach(async () => {
    const apiSpy = jasmine.createSpyObj<CatalogApiService>('CatalogApiService', [
      'getProductBySlug',
      'extractErrorMessage',
    ]);
    apiSpy.getProductBySlug.and.returnValue(of(mockProduct));

    await TestBed.configureTestingModule({
      imports: [ProductDetailPageComponent],
      providers: [
        provideRouter([]),
        { provide: CatalogApiService, useValue: apiSpy },
        { provide: WHATSAPP_NUMBER, useValue: '50765226428' },
        {
          provide: ActivatedRoute,
          useValue: { paramMap: of(convertToParamMap({ slug: 'jean-clasico-indigo' })) },
        },
      ],
    }).compileComponents();
  });

  it('selects size and exposes a standalone single-garment wa.me availability link', () => {
    const fixture = TestBed.createComponent(ProductDetailPageComponent);
    fixture.detectChanges();

    const component = fixture.componentInstance;

    // Select size 32
    component.selectVariant(mockProduct.variants[1]);
    fixture.detectChanges();

    const el = fixture.nativeElement as HTMLElement;
    expect(el.textContent).not.toContain('Agregar a lista de consulta');
    expect(el.textContent).not.toContain('Ver lista de consulta');

    const directWa = el.querySelector('a[href^="https://wa.me/50765226428?text="]') as HTMLAnchorElement | null;
    expect(directWa).toBeTruthy();
    const decoded = decodeURIComponent(directWa!.href);
    expect(decoded).toContain('JCI-IND-32');
    expect(decoded).toContain('Talla: 32');
    expect(decoded).toContain('B/. 39.95');
  });

  it('renders the main product image with natural aspect ratio and bounded max height without cropping', () => {
    const fixture = TestBed.createComponent(ProductDetailPageComponent);
    fixture.detectChanges();

    const el = fixture.nativeElement as HTMLElement;
    const mainImg = el.querySelector('img') as HTMLImageElement | null;
    expect(mainImg).toBeTruthy();
    expect(mainImg?.className).toContain('object-contain');
    expect(mainImg?.className).toContain('h-auto');
    expect(mainImg?.className).toContain('max-h-[380px]');
    expect(mainImg?.className).not.toContain('aspect-[4/5]');
    expect(mainImg?.className).not.toContain('object-cover');
  });
});
