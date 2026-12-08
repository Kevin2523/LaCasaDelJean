import { CommonModule } from '@angular/common';
import { Component, Inject, OnInit, computed, signal } from '@angular/core';
import { RouterLink } from '@angular/router';
import { forkJoin } from 'rxjs';
import { WHATSAPP_NUMBER } from '../../core/config/api-config';
import { CategorySummary, ProductListItem } from '../../core/models/catalog.models';
import { CatalogApiService } from '../../core/services/catalog-api.service';
import { getPlaceholderPhoto } from '../../core/utils/media-placeholders';
import { buildWhatsappInquiryUrl } from '../../core/utils/whatsapp-link';
import { ProductCardComponent } from '../../shared/components/product-card/product-card.component';
import { StateBannerComponent } from '../../shared/components/state-banner/state-banner.component';

@Component({
  selector: 'app-home-page',
  standalone: true,
  imports: [CommonModule, RouterLink, ProductCardComponent, StateBannerComponent],
  template: `
    <!-- Editorial Denim Hero -->
    <section class="bg-cream">
      <div class="mx-auto max-w-[1360px] px-4 pt-10 pb-8 md:px-8 md:pt-14 md:pb-10">
        <div class="grid items-center gap-10 lg:grid-cols-12 lg:gap-12">
          <!-- Left Copy Column -->
          <div class="lg:col-span-5">
            <p class="text-xs font-semibold uppercase tracking-[0.18em] text-terracotta">
              Colección Denim · Panamá
            </p>
            <div class="mt-2.5 h-[2px] w-10 rounded-full bg-terracotta" aria-hidden="true"></div>

            <h1 class="mt-5 font-editorial text-4xl font-bold leading-[1.06] tracking-tight text-denim sm:text-5xl lg:text-[3.5rem]">
              Denim hecho para durar
            </h1>

            <div class="mt-7 flex flex-wrap items-center gap-3.5">
              <a
                routerLink="/catalogo"
                class="inline-flex items-center justify-center gap-2 rounded-full bg-denim px-6 py-3 text-sm font-semibold text-white shadow-sm transition-colors hover:bg-denim-deep"
              >
                <span>Ver catálogo</span>
                <svg class="h-4 w-4" fill="none" viewBox="0 0 24 24" stroke="currentColor" stroke-width="2" aria-hidden="true">
                  <path stroke-linecap="round" stroke-linejoin="round" d="M13.5 4.5 21 12m0 0-7.5 7.5M21 12H3" />
                </svg>
              </a>

              <a
                routerLink="/catalogo"
                [queryParams]="{ in_stock: 'true' }"
                class="inline-flex items-center justify-center rounded-full border border-border-strong bg-white px-6 py-3 text-sm font-semibold text-denim transition-colors hover:border-denim hover:bg-denim-soft/40"
              >
                Disponibles
              </a>
            </div>
          </div>

          <!-- Right Visual Card -->
          <div class="lg:col-span-7">
            <div class="relative aspect-[16/10] overflow-hidden rounded-3xl bg-denim-deep shadow-[0_18px_45px_rgba(22,45,76,0.16)]">
              <img
                src="/hero-denim.jpg"
                width="1280"
                height="800"
                fetchpriority="high"
                (error)="onHeroImageError($event)"
                alt="Jeans denim doblados con costuras en contraste sobre fondo azul marino"
                class="h-full w-full object-cover object-center"
              />

              <!-- Minimal Top-Left Label -->
              <div class="absolute left-6 top-6 border-l-2 border-terracotta pl-3">
                <p class="text-sm font-medium text-white sm:text-base">
                  {{ activeSlide() }}
                </p>
              </div>

              <!-- Bottom-Left Slide Indicator -->
              <div class="absolute bottom-5 left-6 flex items-center gap-2" role="group" aria-label="Destacados de colección">
                @for (slide of heroSlides; track slide; let idx = $index) {
                  <button
                    type="button"
                    (click)="selectSlide(idx)"
                    [attr.aria-label]="'Mostrar ' + slide"
                    [attr.aria-pressed]="activeSlideIndex() === idx"
                    class="h-2.5 rounded-full transition-all"
                    [ngClass]="
                      activeSlideIndex() === idx
                        ? 'w-5 bg-terracotta ring-1 ring-white/80'
                        : 'w-2.5 border border-white/70 bg-transparent hover:bg-white/30'
                    "
                  ></button>
                }
              </div>
            </div>
          </div>
        </div>

        <!-- Concise 4-Column Benefits Bar -->
        <section aria-label="Información del catálogo" class="mt-10 md:mt-12">
          <div class="rounded-2xl border border-border bg-white px-6 py-4 shadow-[0_4px_20px_rgba(22,45,76,0.04)]">
            <div class="grid grid-cols-2 gap-4 lg:grid-cols-4 lg:gap-0 lg:divide-x lg:divide-border">
              <div class="flex items-center gap-3 lg:pr-6">
                <span class="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl bg-terracotta-soft text-xs font-bold text-terracotta">
                  B/.
                </span>
                <p class="text-sm font-semibold text-denim">Precios en PAB</p>
              </div>

              <div class="flex items-center gap-3 lg:px-6">
                <span class="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl bg-terracotta-soft text-terracotta">
                  <svg class="h-4 w-4" fill="none" viewBox="0 0 24 24" stroke="currentColor" stroke-width="1.9" aria-hidden="true">
                    <path stroke-linecap="round" stroke-linejoin="round" d="m21 7.5-9-5.25L3 7.5m18 0-9 5.25m9-5.25v9l-9 5.25M3 7.5l9 5.25M3 7.5v9l9 5.25m0-9v9" />
                  </svg>
                </span>
                <p class="text-sm font-semibold text-denim">Stock indicativo</p>
              </div>

              <div class="flex items-center gap-3 lg:px-6">
                <span class="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl bg-terracotta-soft text-terracotta">
                  <svg class="h-4 w-4" fill="none" viewBox="0 0 24 24" stroke="currentColor" stroke-width="1.9" aria-hidden="true">
                    <path stroke-linecap="round" stroke-linejoin="round" d="M9.568 3H5.25A2.25 2.25 0 0 0 3 5.25v4.318c0 .597.237 1.17.659 1.591l9.581 9.581c.699.699 1.78.872 2.607.33a18.095 18.095 0 0 0 5.223-5.223c.542-.827.369-1.908-.33-2.607L11.16 3.66A2.25 2.25 0 0 0 9.568 3Z" />
                  </svg>
                </span>
                <p class="text-sm font-semibold text-denim">Tallas y colores</p>
              </div>

              <div class="flex items-center gap-3 lg:pl-6">
                <span class="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl bg-terracotta-soft text-terracotta">
                  <svg class="h-4 w-4" fill="none" viewBox="0 0 24 24" stroke="currentColor" stroke-width="1.9" aria-hidden="true">
                    <path stroke-linecap="round" stroke-linejoin="round" d="m3.75 13.5 10.5-11.25L12 10.5h8.25L9.75 21.75 12 13.5H3.75Z" />
                  </svg>
                </span>
                <a
                  [href]="directWhatsappUrl"
                  target="_blank"
                  rel="noopener noreferrer"
                  class="text-sm font-semibold text-denim underline decoration-border-strong transition-colors hover:text-terracotta"
                >
                  WhatsApp directo
                </a>
              </div>
            </div>
          </div>
        </section>
      </div>
    </section>

    <!-- Main Home Content -->
    <div class="mx-auto max-w-[1360px] px-4 py-10 md:px-8 md:py-12">
      @if (errorMessage()) {
        <app-state-banner
          variant="error"
          title="No pudimos cargar el inicio del catálogo"
          [message]="errorMessage()!"
          actionLabel="Reintentar"
          (action)="loadHomeData()"
        />
      } @else {
        <!-- Categories Section -->
        <section aria-labelledby="home-categories-heading">
          <div class="flex flex-wrap items-end justify-between gap-4">
            <div>
              <p class="text-xs font-semibold uppercase tracking-[0.16em] text-terracotta">
                Por línea
              </p>
              <h2 id="home-categories-heading" class="mt-1 font-editorial text-2xl font-bold text-denim sm:text-3xl">
                Categorías
              </h2>
            </div>
            <a
              routerLink="/catalogo"
              class="text-sm font-semibold text-denim hover:text-terracotta hover:underline"
            >
              Ver todo →
            </a>
          </div>

          @if (loading()) {
            <div class="mt-6 grid grid-cols-2 gap-4 lg:grid-cols-4" aria-busy="true">
              @for (item of [1, 2, 3, 4]; track item) {
                <div class="aspect-[4/3] animate-pulse rounded-2xl bg-cream-warm"></div>
              }
            </div>
          } @else if (categories().length === 0) {
            <div class="mt-6">
              <app-state-banner
                variant="empty"
                title="Aún no hay categorías publicadas"
                message="Cuando se activen categorías aparecerán aquí automáticamente."
              />
            </div>
          } @else {
            <div class="mt-6 grid grid-cols-2 gap-4 lg:grid-cols-4">
              @for (cat of categories(); track cat.id) {
                <a
                  [routerLink]="['/catalogo']"
                  [queryParams]="{ categoria: cat.slug }"
                  class="group relative flex aspect-[4/3] flex-col justify-end overflow-hidden rounded-2xl border border-border bg-denim shadow-sm transition-transform duration-300 hover:-translate-y-1"
                >
                  <img
                    [src]="categoryPhotoUrl(cat)"
                    [alt]="cat.name"
                    loading="lazy"
                    class="absolute inset-0 h-full w-full object-cover object-center transition-transform duration-500 group-hover:scale-105"
                  />
                  <div class="absolute inset-0 bg-gradient-to-t from-denim-deep/95 via-denim/30 to-transparent"></div>
                  <div class="relative z-10 p-4 text-white">
                    <h3 class="font-editorial text-lg font-bold leading-tight">{{ cat.name }}</h3>
                  </div>
                </a>
              }
            </div>
          }
        </section>

        <!-- Featured Products Section -->
        <section aria-labelledby="home-featured-heading" class="mt-12">
          <div class="flex flex-wrap items-end justify-between gap-4">
            <div>
              <p class="text-xs font-semibold uppercase tracking-[0.16em] text-terracotta">
                Recién llegados
              </p>
              <h2 id="home-featured-heading" class="mt-1 font-editorial text-2xl font-bold text-denim sm:text-3xl">
                Destacados
              </h2>
            </div>
            <a
              routerLink="/catalogo"
              class="text-sm font-semibold text-denim hover:text-terracotta hover:underline"
            >
              Ver más →
            </a>
          </div>

          @if (loading()) {
            <div class="mt-6 grid grid-cols-1 gap-6 sm:grid-cols-2 lg:grid-cols-4" aria-busy="true">
              @for (item of [1, 2, 3, 4]; track item) {
                <div class="overflow-hidden rounded-2xl border border-border bg-white">
                  <div class="aspect-[4/3] animate-pulse bg-cream-warm"></div>
                  <div class="space-y-2 p-4">
                    <div class="h-3 w-20 animate-pulse rounded bg-cream-warm"></div>
                    <div class="h-5 w-3/4 animate-pulse rounded bg-cream-warm"></div>
                    <div class="h-4 w-24 animate-pulse rounded bg-cream-warm"></div>
                  </div>
                </div>
              }
            </div>
          } @else if (featuredProducts().length === 0) {
            <div class="mt-6">
              <app-state-banner
                variant="empty"
                title="Catálogo en preparación"
                message="Todavía no hay productos publicados disponibles."
              />
            </div>
          } @else {
            <div class="mt-6 grid grid-cols-1 gap-6 sm:grid-cols-2 lg:grid-cols-4">
              @for (product of featuredProducts(); track product.id) {
                <app-product-card [product]="product" />
              }
            </div>
          }
        </section>
      }
    </div>
  `,
})
export class HomePageComponent implements OnInit {
  readonly heroSlides = ['Denim clásico', 'Tiro alto & slim', 'Chaquetas PAB'];
  readonly activeSlideIndex = signal(0);
  readonly activeSlide = computed(() => this.heroSlides[this.activeSlideIndex()]);

  readonly loading = signal(true);
  readonly errorMessage = signal<string | null>(null);
  readonly categories = signal<CategorySummary[]>([]);
  readonly featuredProducts = signal<ProductListItem[]>([]);
  readonly directWhatsappUrl: string;

  constructor(
    private readonly catalogApi: CatalogApiService,
    @Inject(WHATSAPP_NUMBER) whatsappNumber: string
  ) {
    this.directWhatsappUrl = buildWhatsappInquiryUrl(null, whatsappNumber);
  }

  ngOnInit(): void {
    this.loadHomeData();
  }

  selectSlide(index: number): void {
    this.activeSlideIndex.set(index);
  }

  loadHomeData(): void {
    this.loading.set(true);
    this.errorMessage.set(null);

    forkJoin({
      categories: this.catalogApi.listCategories({ page: 1, page_size: 10 }),
      products: this.catalogApi.listProducts({ page: 1, page_size: 8, sort_by: 'newest' }),
    }).subscribe({
      next: ({ categories, products }) => {
        this.categories.set(categories.items);
        this.featuredProducts.set(products.items);
        this.loading.set(false);
      },
      error: (err) => {
        this.errorMessage.set(this.catalogApi.extractErrorMessage(err));
        this.loading.set(false);
      },
    });
  }

  categoryPhotoUrl(category: CategorySummary): string {
    return getPlaceholderPhoto(`${category.slug} ${category.name}`).url;
  }

  onHeroImageError(event: Event): void {
    const img = event.target as HTMLImageElement | null;
    if (!img || img.dataset['fallbackApplied']) {
      return;
    }
    img.dataset['fallbackApplied'] = 'true';
    img.src = '/hero-denim.svg';
  }
}
