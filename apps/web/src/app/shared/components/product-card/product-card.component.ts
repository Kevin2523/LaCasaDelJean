import { CommonModule } from '@angular/common';
import { Component, Input } from '@angular/core';
import { RouterLink } from '@angular/router';
import { ProductListItem } from '../../../core/models/catalog.models';
import { formatPab, getDiscountPercent } from '../../../core/utils/format-pab';
import { HERO_PHOTO, getPlaceholderPhoto, resolveCatalogImageUrl } from '../../../core/utils/media-placeholders';

@Component({
  selector: 'app-product-card',
  standalone: true,
  imports: [CommonModule, RouterLink],
  template: `
    <article
      class="group flex h-full flex-col overflow-hidden rounded-2xl border border-border bg-white shadow-[0_2px_10px_rgba(22,45,76,0.04)] transition-all duration-200 hover:-translate-y-0.5 hover:border-border-strong hover:shadow-[0_10px_28px_rgba(22,45,76,0.09)]"
    >
      <a
        [routerLink]="['/producto', product.slug]"
        class="relative block aspect-[4/3] overflow-hidden bg-denim"
        [attr.aria-label]="'Ver detalle de ' + product.name"
      >
        <img
          [src]="imageUrl"
          [alt]="product.primary_image?.alt_text || product.name"
          (error)="onImageError($event)"
          loading="lazy"
          class="h-full w-full object-cover object-center transition-transform duration-500 group-hover:scale-[1.03]"
        />

        <!-- Top Badges (conditioned to real product data) -->
        <div class="absolute left-3 top-3 flex flex-wrap gap-1.5">
          @if (discountPercent) {
            <span class="rounded-full bg-[#c93b2b] px-2.5 py-0.5 text-[11px] font-bold text-white shadow-sm">
              -{{ discountPercent }}%
            </span>
          }
          @if (stockLabel) {
            <span
              class="rounded-full px-2.5 py-0.5 text-[11px] font-semibold shadow-sm"
              [ngClass]="stockBadgeClass"
            >
              {{ stockLabel }}
            </span>
          }
        </div>
      </a>

      <div class="flex flex-1 flex-col p-4 sm:p-5">
        <p class="text-[11px] font-semibold uppercase tracking-[0.1em] text-ink-muted">
          {{ product.category_name }}
        </p>

        <h3 class="mt-1 text-base font-bold leading-snug text-ink sm:text-[17px]">
          <a
            [routerLink]="['/producto', product.slug]"
            class="transition-colors hover:text-denim focus-visible:rounded-sm"
          >
            {{ product.name }}
          </a>
        </h3>

        <p class="mt-1 text-xs text-ink-muted">SKU: {{ product.sku }}</p>

        <div class="mt-auto pt-3.5">
          <div class="flex flex-wrap items-baseline gap-2">
            <span class="text-lg font-bold tracking-tight text-ink">
              {{ formattedPrice }}
            </span>
            @if (formattedCompareAt) {
              <span class="text-xs text-ink-muted line-through">
                {{ formattedCompareAt }}
              </span>
            }
          </div>

          <div class="mt-2.5 flex items-center justify-between">
            @if (product.published_variant_count > 0) {
              <span class="text-xs text-ink-secondary">
                {{ product.published_variant_count }}
                {{ product.published_variant_count === 1 ? 'variante' : 'variantes' }}
              </span>
            } @else {
              <span></span>
            }
            <a
              [routerLink]="['/producto', product.slug]"
              [attr.aria-label]="'Ver detalle de ' + product.name"
              class="inline-flex h-8 w-8 items-center justify-center rounded-full bg-cream-warm text-denim transition-colors group-hover:bg-denim group-hover:text-white"
            >
              <svg class="h-4 w-4" fill="none" viewBox="0 0 24 24" stroke="currentColor" stroke-width="2" aria-hidden="true">
                <path stroke-linecap="round" stroke-linejoin="round" d="M13.5 4.5 21 12m0 0-7.5 7.5M21 12H3" />
              </svg>
            </a>
          </div>
        </div>
      </div>
    </article>
  `,
})
export class ProductCardComponent {
  @Input({ required: true }) product!: ProductListItem;

  get imageUrl(): string {
    return resolveCatalogImageUrl(
      this.product.primary_image?.storage_path,
      `${this.product.category_slug}-${this.product.slug}`
    );
  }

  get formattedPrice(): string {
    return formatPab(
      this.product.current_price?.amount_pab,
      this.product.current_price?.currency
    );
  }

  get formattedCompareAt(): string | null {
    const compareAt = this.product.current_price?.compare_at_pab;
    if (!compareAt) {
      return null;
    }
    return formatPab(compareAt, this.product.current_price?.currency);
  }

  get discountPercent(): number | null {
    return getDiscountPercent(
      this.product.current_price?.amount_pab,
      this.product.current_price?.compare_at_pab
    );
  }

  get stockLabel(): string {
    if (!this.product.in_stock || this.product.available_stock <= 0) {
      return 'Agotado';
    }
    if (this.product.available_stock <= 3) {
      return 'Pocas unidades';
    }
    return 'Disponible';
  }

  get stockBadgeClass(): string {
    if (!this.product.in_stock || this.product.available_stock <= 0) {
      return 'bg-[#e5e7eb] text-[#374151]';
    }
    if (this.product.available_stock <= 3) {
      return 'bg-[#ffedd5] text-[#9a3412]';
    }
    return 'bg-[#dcfce7] text-[#166534]';
  }

  onImageError(event: Event): void {
    const img = event.target as HTMLImageElement | null;
    if (!img || img.dataset['fallbackApplied']) {
      return;
    }
    img.dataset['fallbackApplied'] = 'true';
    const placeholder = getPlaceholderPhoto(this.product.category_slug || this.product.slug).url;
    img.src = img.src === placeholder ? HERO_PHOTO.url : placeholder;
  }
}
