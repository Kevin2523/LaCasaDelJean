import { TestBed } from '@angular/core/testing';
import { ActivatedRoute, convertToParamMap, ParamMap, provideRouter, Router } from '@angular/router';
import { BehaviorSubject, of } from 'rxjs';
import { ProductListItem } from '../../core/models/catalog.models';
import { CatalogApiService } from '../../core/services/catalog-api.service';
import { CatalogPageComponent } from './catalog-page.component';

describe('CatalogPageComponent (color filter UX)', () => {
  const mockWhiteSneaker: ProductListItem = {
    id: 'prod-nb-530',
    category_id: 'cat-zapatillas',
    category_name: 'Zapatillas',
    category_slug: 'zapatillas',
    sku: 'NB-530-WHT',
    name: 'New Balance 530 Blanco',
    slug: 'new-balance-530-blanco',
    description: 'Zapatilla clásica blanca.',
    publication_status: 'published',
    published_at: '2026-01-01T00:00:00Z',
    current_price: {
      id: 'price-nb-530',
      product_id: 'prod-nb-530',
      variant_id: null,
      amount_pab: '89.95',
      compare_at_pab: null,
      currency: 'PAB',
      is_current: true,
      valid_from: '2026-01-01T00:00:00Z',
      valid_to: null,
      created_at: '2026-01-01T00:00:00Z',
    },
    primary_image: null,
    available_stock: 5,
    in_stock: true,
    published_variant_count: 3,
    created_at: '2026-01-01T00:00:00Z',
    updated_at: '2026-01-01T00:00:00Z',
  };

  let queryParams$: BehaviorSubject<ParamMap>;
  let apiSpy: jasmine.SpyObj<CatalogApiService>;
  let router: Router;

  beforeEach(async () => {
    queryParams$ = new BehaviorSubject<ParamMap>(convertToParamMap({}));
    apiSpy = jasmine.createSpyObj<CatalogApiService>('CatalogApiService', [
      'listCategories',
      'listProducts',
      'extractErrorMessage',
    ]);
    apiSpy.listCategories.and.returnValue(
      of({
        items: [
          {
            id: 'cat-zapatillas',
            name: 'Zapatillas',
            slug: 'zapatillas',
            description: null,
            parent_id: null,
            display_order: 1,
            is_active: true,
            created_at: '2026-01-01T00:00:00Z',
            updated_at: '2026-01-01T00:00:00Z',
          },
        ],
        total: 1,
        page: 1,
        page_size: 50,
        total_pages: 1,
      })
    );
    apiSpy.listProducts.and.returnValue(
      of({
        items: [mockWhiteSneaker],
        total: 1,
        page: 1,
        page_size: 12,
        total_pages: 1,
      })
    );

    await TestBed.configureTestingModule({
      imports: [CatalogPageComponent],
      providers: [
        provideRouter([]),
        { provide: CatalogApiService, useValue: apiSpy },
        {
          provide: ActivatedRoute,
          useValue: {
            queryParamMap: queryParams$.asObservable(),
          },
        },
      ],
    }).compileComponents();

    router = TestBed.inject(Router);
    spyOn(router, 'navigate').and.resolveTo(true);
  });

  it('loads /catalogo without any preselected color and marks "Todos los colores" as active', () => {
    const fixture = TestBed.createComponent(CatalogPageComponent);
    fixture.detectChanges();

    const component = fixture.componentInstance;
    const host = fixture.nativeElement as HTMLElement;

    expect(component.color).toBe('');
    expect(component.hasActiveFilters).toBeFalse();
    expect(apiSpy.listProducts).toHaveBeenCalledWith(
      jasmine.objectContaining({
        color: undefined,
      })
    );

    const allColorsBtn = Array.from(host.querySelectorAll('button')).find((btn) =>
      btn.textContent?.includes('Todos los colores')
    );
    expect(allColorsBtn).toBeTruthy();
    expect(allColorsBtn?.getAttribute('aria-pressed')).toBe('true');

    const allSizesBtn = Array.from(host.querySelectorAll('button')).find((btn) =>
      btn.textContent?.includes('Todas las tallas')
    );
    expect(allSizesBtn).toBeTruthy();
    expect(allSizesBtn?.getAttribute('aria-pressed')).toBe('true');

    const allPricesBtn = Array.from(host.querySelectorAll('button')).find((btn) =>
      btn.textContent?.includes('Todos los precios')
    );
    expect(allPricesBtn).toBeTruthy();
    expect(allPricesBtn?.getAttribute('aria-pressed')).toBe('true');

    const availabilityGroup = host.querySelector('[aria-label="Filtrar por disponibilidad"]');
    const allAvailabilityBtn = Array.from(availabilityGroup?.querySelectorAll('button') ?? []).find(
      (btn) => btn.textContent?.trim() === 'Todos'
    );
    expect(allAvailabilityBtn).toBeTruthy();
    expect(allAvailabilityBtn?.getAttribute('aria-pressed')).toBe('true');

    expect(host.textContent).toContain('New Balance 530 Blanco');
  });

  it('applies a color filter only when chosen and clears it via "Todos los colores"', () => {
    const fixture = TestBed.createComponent(CatalogPageComponent);
    fixture.detectChanges();

    const component = fixture.componentInstance;
    component.toggleColorSwatch('Negro');

    expect(component.color).toBe('Negro');
    expect(router.navigate).toHaveBeenCalledWith(
      [],
      jasmine.objectContaining({
        queryParams: jasmine.objectContaining({ color: 'Negro' }),
      })
    );

    component.clearColorFilter();

    expect(component.color).toBe('');
    expect(router.navigate).toHaveBeenCalledWith(
      [],
      jasmine.objectContaining({
        queryParams: jasmine.objectContaining({ color: null }),
      })
    );
  });

  it('preserves intentional URL color filter, shows active chip, and explains active filters in empty state', () => {
    apiSpy.listProducts.and.returnValue(
      of({
        items: [],
        total: 0,
        page: 1,
        page_size: 12,
        total_pages: 1,
      })
    );
    queryParams$.next(convertToParamMap({ color: 'Negro' }));

    const fixture = TestBed.createComponent(CatalogPageComponent);
    fixture.detectChanges();

    const component = fixture.componentInstance;
    const host = fixture.nativeElement as HTMLElement;

    expect(component.color).toBe('Negro');
    expect(apiSpy.listProducts).toHaveBeenCalledWith(
      jasmine.objectContaining({
        color: 'Negro',
      })
    );

    expect(host.textContent).toContain('Filtros activos:');
    expect(host.textContent).toContain('Color: Negro');
    expect(component.emptyStateMessage).toContain('Color: Negro');

    const removeChipBtn = host.querySelector(
      'button[aria-label="Quitar filtro Color: Negro"]'
    ) as HTMLButtonElement | null;
    expect(removeChipBtn).toBeTruthy();

    removeChipBtn?.click();
    expect(component.color).toBe('');
    expect(router.navigate).toHaveBeenCalledWith(
      [],
      jasmine.objectContaining({
        queryParams: jasmine.objectContaining({ color: null }),
      })
    );
  });
});
