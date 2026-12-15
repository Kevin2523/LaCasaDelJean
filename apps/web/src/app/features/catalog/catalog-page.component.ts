import { CommonModule } from '@angular/common';
import { Component, OnDestroy, OnInit, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { ActivatedRoute, Router } from '@angular/router';
import { Subscription } from 'rxjs';
import {
  CategorySummary,
  ProductListItem,
  ProductListQuery,
  ProductSortBy,
} from '../../core/models/catalog.models';
import { CatalogApiService } from '../../core/services/catalog-api.service';
import { ProductCardComponent } from '../../shared/components/product-card/product-card.component';
import { StateBannerComponent } from '../../shared/components/state-banner/state-banner.component';

interface ColorSwatchOption {
  label: string;
  value: string;
  hex: string;
}

@Component({
  selector: 'app-catalog-page',
  standalone: true,
  imports: [CommonModule, FormsModule, ProductCardComponent, StateBannerComponent],
  template: `
    <div class="mx-auto max-w-[1360px] px-4 py-6 md:px-8 md:py-8">
      <!-- Compact Horizontal Category Strip -->
      @if (categories().length > 0) {
        <nav
          aria-label="Categorías rápidas"
          class="mb-6 flex items-center gap-1.5 overflow-x-auto rounded-2xl border border-border bg-white p-1.5 shadow-[0_2px_10px_rgba(22,45,76,0.04)]"
        >
          <button
            type="button"
            (click)="selectCategory('')"
            [attr.aria-pressed]="categorySlug === ''"
            class="shrink-0 rounded-xl px-4 py-2 text-sm font-semibold transition-colors"
            [ngClass]="
              categorySlug === ''
                ? 'bg-denim text-white shadow-xs'
                : 'text-ink-secondary hover:bg-cream-warm/80 hover:text-denim'
            "
          >
            Todas
          </button>
          @for (cat of categories(); track cat.id) {
            <button
              type="button"
              (click)="selectCategory(cat.slug)"
              [attr.aria-pressed]="categorySlug === cat.slug"
              class="shrink-0 rounded-xl px-4 py-2 text-sm font-medium transition-colors"
              [ngClass]="
                categorySlug === cat.slug
                  ? 'bg-denim font-semibold text-white shadow-xs'
                  : 'text-ink-secondary hover:bg-cream-warm/80 hover:text-denim'
              "
            >
              {{ cat.name }}
            </button>
          }
        </nav>
      }

      <div class="grid items-start gap-8 lg:grid-cols-[270px_minmax(0,1fr)]">
        <!-- Mobile Filters Toggle Bar -->
        <div class="flex items-center justify-between gap-3 lg:hidden">
          <div>
            <h1 class="text-2xl font-bold tracking-tight text-ink">
              {{ activeCategoryName || 'Catálogo' }}
            </h1>
            <p class="mt-0.5 text-sm text-ink-secondary">
              Explora nuestra colección y encuentra lo que buscas.
            </p>
          </div>
          <button
            type="button"
            (click)="mobileFiltersOpen.set(!mobileFiltersOpen())"
            [attr.aria-expanded]="mobileFiltersOpen()"
            class="inline-flex shrink-0 items-center gap-2 rounded-xl border border-border-strong bg-white px-4 py-2 text-sm font-medium text-denim hover:bg-cream-warm"
          >
            <svg class="h-4 w-4" fill="none" viewBox="0 0 24 24" stroke="currentColor" stroke-width="2" aria-hidden="true">
              <path stroke-linecap="round" stroke-linejoin="round" d="M10.5 6h9.75M10.5 6a1.5 1.5 0 1 1-3 0m3 0a1.5 1.5 0 1 0-3 0M3.75 6H7.5m3 12h9.75m-9.75 0a1.5 1.5 0 0 1-3 0m3 0a1.5 1.5 0 0 0-3 0m-3.75 0H7.5m9-6h3.75m-3.75 0a1.5 1.5 0 0 1-3 0m3 0a1.5 1.5 0 0 0-3 0m-9.75 0h9.75" />
            </svg>
            <span>Filtros</span>
            @if (activeFilterChips.length > 0) {
              <span
                class="inline-flex h-5 min-w-5 items-center justify-center rounded-full bg-denim px-1.5 text-xs font-semibold text-white"
              >
                {{ activeFilterChips.length }}
              </span>
            }
          </button>
        </div>

        <!-- Filters Sidebar Card -->
        <aside
          aria-label="Filtros del catálogo"
          [class.hidden]="!mobileFiltersOpen()"
          [class.lg:block]="true"
        >
          <form
            (ngSubmit)="applyFilters(1)"
            class="rounded-2xl border border-border bg-white p-5 shadow-[0_2px_10px_rgba(22,45,76,0.04)]"
          >
            <!-- Filter Card Header -->
            <div class="flex items-center justify-between pb-4">
              <div class="flex items-center gap-2 text-ink">
                <svg class="h-4 w-4 text-denim" fill="none" viewBox="0 0 24 24" stroke="currentColor" stroke-width="2" aria-hidden="true">
                  <path stroke-linecap="round" stroke-linejoin="round" d="M10.5 6h9.75M10.5 6a1.5 1.5 0 1 1-3 0m3 0a1.5 1.5 0 1 0-3 0M3.75 6H7.5m3 12h9.75m-9.75 0a1.5 1.5 0 0 1-3 0m3 0a1.5 1.5 0 0 0-3 0m-3.75 0H7.5m9-6h3.75m-3.75 0a1.5 1.5 0 0 1-3 0m3 0a1.5 1.5 0 0 0-3 0m-9.75 0h9.75" />
                </svg>
                <span class="text-base font-bold">Filtros</span>
              </div>
              <button
                type="button"
                (click)="clearFilters()"
                class="text-xs font-semibold text-denim transition-colors hover:text-terracotta hover:underline"
              >
                Limpiar
              </button>
            </div>

            <!-- Category Accordion -->
            <div class="border-t border-border py-4">
              <button
                type="button"
                (click)="catOpen.set(!catOpen())"
                [attr.aria-expanded]="catOpen()"
                class="flex w-full items-center justify-between text-left text-sm font-semibold text-ink"
              >
                <span>Categoría</span>
                <svg
                  class="h-4 w-4 text-ink-secondary transition-transform"
                  [class.rotate-180]="!catOpen()"
                  fill="none"
                  viewBox="0 0 24 24"
                  stroke="currentColor"
                  stroke-width="2"
                  aria-hidden="true"
                >
                  <path stroke-linecap="round" stroke-linejoin="round" d="m4.5 15.75 7.5-7.5 7.5 7.5" />
                </svg>
              </button>

              @if (catOpen()) {
                <div class="mt-3 space-y-1">
                  <button
                    type="button"
                    (click)="selectCategory('')"
                    class="flex w-full items-center gap-2.5 rounded-lg px-2.5 py-2 text-left text-sm transition-colors"
                    [ngClass]="
                      categorySlug === ''
                        ? 'bg-cream-warm/80 font-semibold text-ink'
                        : 'text-ink-secondary hover:bg-cream-warm/50 hover:text-ink'
                    "
                  >
                    <span
                      class="flex h-4 w-4 shrink-0 items-center justify-center rounded-full border"
                      [ngClass]="
                        categorySlug === ''
                          ? 'border-denim bg-denim'
                          : 'border-border-strong bg-white'
                      "
                    >
                      @if (categorySlug === '') {
                        <span class="h-1.5 w-1.5 rounded-full bg-white"></span>
                      }
                    </span>
                    <span>Todas</span>
                  </button>

                  @for (cat of categories(); track cat.id) {
                    <button
                      type="button"
                      (click)="selectCategory(cat.slug)"
                      class="flex w-full items-center gap-2.5 rounded-lg px-2.5 py-2 text-left text-sm transition-colors"
                      [ngClass]="
                        categorySlug === cat.slug
                          ? 'bg-cream-warm/80 font-semibold text-ink'
                          : 'text-ink-secondary hover:bg-cream-warm/50 hover:text-ink'
                      "
                    >
                      <span
                        class="flex h-4 w-4 shrink-0 items-center justify-center rounded-full border"
                        [ngClass]="
                          categorySlug === cat.slug
                            ? 'border-denim bg-denim'
                            : 'border-border-strong bg-white'
                        "
                      >
                        @if (categorySlug === cat.slug) {
                          <span class="h-1.5 w-1.5 rounded-full bg-white"></span>
                        }
                      </span>
                      <span>{{ cat.name }}</span>
                    </button>
                  }
                </div>
              }
            </div>

            <!-- Size Accordion -->
            <div class="border-t border-border py-4">
              <button
                type="button"
                (click)="sizeOpen.set(!sizeOpen())"
                [attr.aria-expanded]="sizeOpen()"
                class="flex w-full items-center justify-between text-left text-sm font-semibold text-ink"
              >
                <span class="flex items-center gap-2">
                  <span>Talla</span>
                  <span class="text-xs font-normal text-ink-secondary">
                    {{ size ? size : 'Todas' }}
                  </span>
                </span>
                <svg
                  class="h-4 w-4 text-ink-secondary transition-transform"
                  [class.rotate-180]="!sizeOpen()"
                  fill="none"
                  viewBox="0 0 24 24"
                  stroke="currentColor"
                  stroke-width="2"
                  aria-hidden="true"
                >
                  <path stroke-linecap="round" stroke-linejoin="round" d="m4.5 15.75 7.5-7.5 7.5 7.5" />
                </svg>
              </button>

              @if (sizeOpen()) {
                <div class="mt-3 space-y-3">
                  <button
                    type="button"
                    (click)="clearSizeFilter()"
                    [attr.aria-pressed]="!size"
                    class="inline-flex w-full items-center justify-between rounded-lg border px-3 py-1.5 text-xs font-medium transition-colors"
                    [ngClass]="
                      !size
                        ? 'border-denim bg-denim text-white font-semibold'
                        : 'border-border-strong bg-white text-ink-secondary hover:border-denim hover:text-denim'
                    "
                  >
                    <span>Todas las tallas</span>
                    <span class="text-[11px] opacity-85">Sin filtro</span>
                  </button>
                  @for (group of sizeGroups; track group.label) {
                    <div>
                      <p class="mb-2 text-xs font-medium text-ink-secondary">{{ group.label }}</p>
                      <div class="flex flex-wrap gap-1.5">
                        @for (s of group.values; track s) {
                          <button
                            type="button"
                            (click)="toggleSize(s)"
                            [attr.aria-pressed]="size === s"
                            class="min-w-[38px] rounded-lg border px-2.5 py-1.5 text-center text-xs font-medium transition-colors"
                            [ngClass]="
                              size === s
                                ? 'border-denim bg-denim text-white font-semibold'
                                : 'border-border-strong bg-white text-ink-secondary hover:border-denim hover:text-denim'
                            "
                          >
                            {{ s }}
                          </button>
                        }
                      </div>
                    </div>
                  }
                </div>
              }
            </div>

            <!-- Color Accordion -->
            <div class="border-t border-border py-4">
              <button
                type="button"
                (click)="colorOpen.set(!colorOpen())"
                [attr.aria-expanded]="colorOpen()"
                class="flex w-full items-center justify-between text-left text-sm font-semibold text-ink"
              >
                <span class="flex items-center gap-2">
                  <span>Color</span>
                  <span class="text-xs font-normal text-ink-secondary">
                    {{ color.trim() ? color.trim() : 'Todos' }}
                  </span>
                </span>
                <svg
                  class="h-4 w-4 text-ink-secondary transition-transform"
                  [class.rotate-180]="!colorOpen()"
                  fill="none"
                  viewBox="0 0 24 24"
                  stroke="currentColor"
                  stroke-width="2"
                  aria-hidden="true"
                >
                  <path stroke-linecap="round" stroke-linejoin="round" d="m4.5 15.75 7.5-7.5 7.5 7.5" />
                </svg>
              </button>

              @if (colorOpen()) {
                <div class="mt-3 space-y-3">
                  <button
                    type="button"
                    (click)="clearColorFilter()"
                    [attr.aria-pressed]="!color.trim()"
                    class="inline-flex w-full items-center justify-between rounded-lg border px-3 py-1.5 text-xs font-medium transition-colors"
                    [ngClass]="
                      !color.trim()
                        ? 'border-denim bg-denim text-white font-semibold'
                        : 'border-border-strong bg-white text-ink-secondary hover:border-denim hover:text-denim'
                    "
                  >
                    <span>Todos los colores</span>
                    <span class="text-[11px] opacity-85">Sin filtro</span>
                  </button>

                  <div class="flex flex-wrap items-center gap-2" role="group" aria-label="Colores disponibles">
                    @for (swatch of colorSwatches; track swatch.value) {
                      <button
                        type="button"
                        (click)="toggleColorSwatch(swatch.value)"
                        [title]="swatch.label"
                        [attr.aria-label]="'Filtrar por color ' + swatch.label"
                        [attr.aria-pressed]="color.trim().toLowerCase() === swatch.value.toLowerCase()"
                        class="h-7 w-7 rounded-full border border-black/20 transition-transform hover:scale-105"
                        [style.background-color]="swatch.hex"
                        [ngClass]="
                          color.trim().toLowerCase() === swatch.value.toLowerCase()
                            ? 'ring-2 ring-denim ring-offset-2'
                            : ''
                        "
                      ></button>
                    }
                    <button
                      type="button"
                      (click)="customColorOpen.set(!customColorOpen())"
                      [attr.aria-expanded]="customColorOpen()"
                      aria-label="Escribir otro color"
                      title="Otro color"
                      class="inline-flex h-7 w-7 items-center justify-center rounded-full border border-border-strong bg-white text-xs font-bold text-ink-secondary hover:border-denim hover:text-denim"
                    >
                      +
                    </button>
                  </div>

                  @if (customColorOpen() || (color.trim() && !isPresetColor(color.trim()))) {
                    <div>
                      <label for="catalog-color" class="sr-only">Color personalizado</label>
                      <input
                        id="catalog-color"
                        name="color"
                        type="text"
                        [(ngModel)]="color"
                        placeholder="Ej. Blanco, Azul Índigo, Negro"
                        class="w-full rounded-lg border border-border-strong bg-white px-3 py-1.5 text-sm text-ink placeholder:text-ink-muted focus:border-denim focus:outline-none"
                      />
                    </div>
                  }
                </div>
              }
            </div>

            <!-- Price Accordion -->
            <div class="border-t border-border py-4">
              <button
                type="button"
                (click)="priceOpen.set(!priceOpen())"
                [attr.aria-expanded]="priceOpen()"
                class="flex w-full items-center justify-between text-left text-sm font-semibold text-ink"
              >
                <span class="flex items-center gap-2">
                  <span>Precio (B/.)</span>
                  <span class="text-xs font-normal text-ink-secondary">
                    {{ minPricePab !== '' || maxPricePab !== '' ? 'Activo' : 'Todos' }}
                  </span>
                </span>
                <svg
                  class="h-4 w-4 text-ink-secondary transition-transform"
                  [class.rotate-180]="!priceOpen()"
                  fill="none"
                  viewBox="0 0 24 24"
                  stroke="currentColor"
                  stroke-width="2"
                  aria-hidden="true"
                >
                  <path stroke-linecap="round" stroke-linejoin="round" d="m4.5 15.75 7.5-7.5 7.5 7.5" />
                </svg>
              </button>

              @if (priceOpen()) {
                <div class="mt-3 space-y-2.5">
                  <button
                    type="button"
                    (click)="clearPriceFilter()"
                    [attr.aria-pressed]="minPricePab === '' && maxPricePab === ''"
                    class="inline-flex w-full items-center justify-between rounded-lg border px-3 py-1.5 text-xs font-medium transition-colors"
                    [ngClass]="
                      minPricePab === '' && maxPricePab === ''
                        ? 'border-denim bg-denim text-white font-semibold'
                        : 'border-border-strong bg-white text-ink-secondary hover:border-denim hover:text-denim'
                    "
                  >
                    <span>Todos los precios</span>
                    <span class="text-[11px] opacity-85">Sin filtro</span>
                  </button>

                  <div class="flex items-center gap-2">
                    <div class="flex-1">
                      <label for="min-price" class="sr-only">Precio mínimo B/.</label>
                      <input
                        id="min-price"
                        name="minPrice"
                        type="number"
                        min="0"
                        step="0.01"
                        [(ngModel)]="minPricePab"
                        placeholder="Mínimo"
                        class="w-full rounded-lg border border-border-strong bg-white px-3 py-2 text-sm text-ink placeholder:text-ink-muted focus:border-denim focus:outline-none"
                      />
                    </div>
                    <span class="text-ink-muted">–</span>
                    <div class="flex-1">
                      <label for="max-price" class="sr-only">Precio máximo B/.</label>
                      <input
                        id="max-price"
                        name="maxPrice"
                        type="number"
                        min="0"
                        step="0.01"
                        [(ngModel)]="maxPricePab"
                        placeholder="Máximo"
                        class="w-full rounded-lg border border-border-strong bg-white px-3 py-2 text-sm text-ink placeholder:text-ink-muted focus:border-denim focus:outline-none"
                      />
                    </div>
                  </div>
                </div>
              }
            </div>

            <!-- Availability -->
            <div class="border-t border-border pt-4">
              <div class="mb-2.5 flex items-center justify-between text-sm font-semibold text-ink">
                <span>Disponibilidad</span>
                <span class="text-xs font-normal text-ink-secondary">
                  {{ inStockOnly ? 'Disponibles' : 'Todos' }}
                </span>
              </div>
              <div class="grid grid-cols-2 gap-1.5" role="group" aria-label="Filtrar por disponibilidad">
                <button
                  type="button"
                  (click)="setAvailability(false)"
                  [attr.aria-pressed]="!inStockOnly"
                  class="rounded-lg border px-2.5 py-1.5 text-center text-xs font-medium transition-colors"
                  [ngClass]="
                    !inStockOnly
                      ? 'border-denim bg-denim text-white font-semibold'
                      : 'border-border-strong bg-white text-ink-secondary hover:border-denim hover:text-denim'
                  "
                >
                  Todos
                </button>
                <button
                  type="button"
                  (click)="setAvailability(true)"
                  [attr.aria-pressed]="inStockOnly"
                  class="rounded-lg border px-2.5 py-1.5 text-center text-xs font-medium transition-colors"
                  [ngClass]="
                    inStockOnly
                      ? 'border-denim bg-denim text-white font-semibold'
                      : 'border-border-strong bg-white text-ink-secondary hover:border-denim hover:text-denim'
                  "
                >
                  Disponibles
                </button>
              </div>
            </div>

            <!-- Apply Filters Button -->
            <div class="pt-5">
              <button
                type="submit"
                class="inline-flex w-full items-center justify-center gap-2 rounded-xl bg-denim px-4 py-2.5 text-sm font-semibold text-white transition-colors hover:bg-denim-deep"
              >
                <svg class="h-4 w-4" fill="none" viewBox="0 0 24 24" stroke="currentColor" stroke-width="2" aria-hidden="true">
                  <path stroke-linecap="round" stroke-linejoin="round" d="M12 3c2.755 0 5.455.232 8.083.678.533.09.917.556.917 1.096v1.044a2.25 2.25 0 0 1-.659 1.591l-5.432 5.432a2.25 2.25 0 0 0-.659 1.591v2.927a2.25 2.25 0 0 1-1.244 2.013L9.75 21v-6.568a2.25 2.25 0 0 0-.659-1.591L3.659 7.409A2.25 2.25 0 0 1 3 5.818V4.774c0-.54.384-1.006.917-1.096A48.32 48.32 0 0 1 12 3Z" />
                </svg>
                Aplicar filtros
              </button>
            </div>
          </form>
        </aside>

        <!-- Product Grid Column -->
        <section aria-label="Resultados del catálogo">
          <!-- Desktop Title + Count & Sort Bar -->
          <div class="mb-6 flex flex-col gap-3 sm:flex-row sm:items-end sm:justify-between">
            <div class="hidden lg:block">
              <h1 class="text-3xl font-bold tracking-tight text-ink sm:text-[2.1rem]">
                {{ activeCategoryName || 'Catálogo' }}
              </h1>
              <p class="mt-1 text-sm text-ink-secondary">
                Explora nuestra colección y encuentra lo que buscas.
              </p>
            </div>

            <div class="flex items-center justify-between gap-4 sm:justify-end">
              <span class="text-sm text-ink-secondary">
                @if (!loading() && !errorMessage()) {
                  {{ total() }} {{ total() === 1 ? 'producto' : 'productos' }}
                }
              </span>

              <div class="flex items-center gap-2">
                <label for="sort-select" class="sr-only">Ordenar por</label>
                <select
                  id="sort-select"
                  [(ngModel)]="sortBy"
                  (ngModelChange)="applyFilters(1)"
                  class="rounded-xl border border-border-strong bg-white px-3.5 py-2 text-sm font-medium text-ink focus:border-denim focus:outline-none"
                >
                  <option value="newest">Ordenar por: Más recientes</option>
                  <option value="price_asc">Precio: menor a mayor (B/.)</option>
                  <option value="price_desc">Precio: mayor a menor (B/.)</option>
                  <option value="name_asc">Nombre: A – Z</option>
                  <option value="name_desc">Nombre: Z – A</option>
                </select>
              </div>
            </div>
          </div>

          @if (activeFilterChips.length > 0) {
            <div
              aria-label="Filtros activos"
              class="mb-5 flex flex-wrap items-center gap-2 rounded-xl border border-border bg-cream-warm/50 px-3.5 py-2.5"
            >
              <span class="text-xs font-semibold text-ink-secondary">Filtros activos:</span>
              @for (chip of activeFilterChips; track chip.key) {
                <button
                  type="button"
                  (click)="removeFilter(chip.key)"
                  [attr.aria-label]="'Quitar filtro ' + chip.label"
                  class="inline-flex items-center gap-1.5 rounded-full border border-denim/25 bg-white px-3 py-1 text-xs font-medium text-denim transition-colors hover:border-denim hover:bg-denim hover:text-white"
                >
                  <span>{{ chip.label }}</span>
                  <span aria-hidden="true" class="font-bold">×</span>
                </button>
              }
              <button
                type="button"
                (click)="clearFilters()"
                class="ml-auto text-xs font-semibold text-denim transition-colors hover:text-terracotta hover:underline"
              >
                Limpiar todos
              </button>
            </div>
          }

          @if (loading()) {
            <div class="grid grid-cols-1 gap-6 sm:grid-cols-2 lg:grid-cols-3" aria-busy="true">
              @for (item of [1, 2, 3, 4, 5, 6]; track item) {
                <div class="overflow-hidden rounded-2xl border border-border bg-white">
                  <div class="aspect-[4/3] animate-pulse bg-cream-warm"></div>
                  <div class="space-y-2 p-5">
                    <div class="h-3 w-20 animate-pulse rounded bg-cream-warm"></div>
                    <div class="h-5 w-3/4 animate-pulse rounded bg-cream-warm"></div>
                    <div class="h-4 w-24 animate-pulse rounded bg-cream-warm"></div>
                  </div>
                </div>
              }
            </div>
          } @else if (errorMessage()) {
            <app-state-banner
              variant="error"
              title="Error al consultar el catálogo"
              [message]="errorMessage()!"
              actionLabel="Reintentar"
              (action)="fetchProducts()"
            />
          } @else if (products().length === 0) {
            <app-state-banner
              variant="empty"
              [title]="hasActiveFilters ? 'No encontramos prendas con estos filtros' : 'No hay productos disponibles'"
              [message]="emptyStateMessage"
              [actionLabel]="hasActiveFilters ? 'Limpiar filtros' : ''"
              (action)="clearFilters()"
            />
          } @else {
            <div class="grid grid-cols-1 gap-6 sm:grid-cols-2 lg:grid-cols-3">
              @for (product of products(); track product.id) {
                <app-product-card [product]="product" />
              }
            </div>

            <!-- Pagination -->
            @if (totalPages() > 1) {
              <nav
                aria-label="Paginación de resultados"
                class="mt-10 flex items-center justify-center gap-3"
              >
                <button
                  type="button"
                  [disabled]="page() <= 1"
                  (click)="goToPage(page() - 1)"
                  class="rounded-full border border-border-strong bg-white px-4 py-2 text-sm font-medium text-denim transition-colors hover:bg-cream-warm disabled:cursor-not-allowed disabled:opacity-40"
                >
                  ← Anterior
                </button>
                <span class="text-sm font-medium text-ink-secondary">
                  Página {{ page() }} de {{ totalPages() }}
                </span>
                <button
                  type="button"
                  [disabled]="page() >= totalPages()"
                  (click)="goToPage(page() + 1)"
                  class="rounded-full border border-border-strong bg-white px-4 py-2 text-sm font-medium text-denim transition-colors hover:bg-cream-warm disabled:cursor-not-allowed disabled:opacity-40"
                >
                  Siguiente →
                </button>
              </nav>
            }
          }
        </section>
      </div>
    </div>
  `,
})
export class CatalogPageComponent implements OnInit, OnDestroy {
  readonly sizeGroups = [
    {
      label: 'Numéricas (incluye zapatillas 28–45)',
      values: Array.from({ length: 18 }, (_, index) => String(index + 28)),
    },
    { label: 'Letras', values: ['S', 'M', 'L', 'XL'] },
  ];
  readonly colorSwatches: ColorSwatchOption[] = [
    { label: 'Blanco', value: 'Blanco', hex: '#ffffff' },
    { label: 'Azul Índigo', value: 'Azul Índigo', hex: '#162d4c' },
    { label: 'Azul Medio', value: 'Azul Medio', hex: '#3b6496' },
    { label: 'Celeste', value: 'Celeste', hex: '#7ca2cc' },
    { label: 'Negro', value: 'Negro', hex: '#1f242d' },
    { label: 'Arena', value: 'Arena', hex: '#e7d4b5' },
  ];

  readonly mobileFiltersOpen = signal(false);
  readonly catOpen = signal(true);
  readonly sizeOpen = signal(true);
  readonly colorOpen = signal(true);
  readonly priceOpen = signal(true);
  readonly customColorOpen = signal(false);

  readonly loading = signal(true);
  readonly errorMessage = signal<string | null>(null);
  readonly categories = signal<CategorySummary[]>([]);
  readonly products = signal<ProductListItem[]>([]);
  readonly total = signal(0);
  readonly page = signal(1);
  readonly totalPages = signal(1);

  search = '';
  categorySlug = '';
  size = '';
  color = '';
  minPricePab = '';
  maxPricePab = '';
  inStockOnly = false;
  sortBy: ProductSortBy = 'newest';

  private querySub?: Subscription;

  constructor(
    private readonly catalogApi: CatalogApiService,
    private readonly route: ActivatedRoute,
    private readonly router: Router
  ) {}

  get activeCategoryName(): string | null {
    if (!this.categorySlug) {
      return null;
    }
    return this.categories().find((c) => c.slug === this.categorySlug)?.name ?? null;
  }

  get activeFilterChips(): Array<{
    key: 'search' | 'category' | 'size' | 'color' | 'price' | 'inStock';
    label: string;
  }> {
    const chips: Array<{
      key: 'search' | 'category' | 'size' | 'color' | 'price' | 'inStock';
      label: string;
    }> = [];

    if (this.search.trim()) {
      chips.push({ key: 'search', label: `Búsqueda: ${this.search.trim()}` });
    }
    if (this.categorySlug) {
      chips.push({
        key: 'category',
        label: `Categoría: ${this.activeCategoryName ?? this.categorySlug}`,
      });
    }
    if (this.size) {
      chips.push({ key: 'size', label: `Talla: ${this.size}` });
    }
    if (this.color.trim()) {
      chips.push({ key: 'color', label: `Color: ${this.color.trim()}` });
    }
    if (this.minPricePab !== '' || this.maxPricePab !== '') {
      const min = this.minPricePab !== '' ? `B/. ${this.minPricePab}` : 'B/. 0';
      const max = this.maxPricePab !== '' ? `B/. ${this.maxPricePab}` : '∞';
      chips.push({ key: 'price', label: `Precio: ${min} – ${max}` });
    }
    if (this.inStockOnly) {
      chips.push({ key: 'inStock', label: 'Solo disponibles' });
    }

    return chips;
  }

  get emptyStateMessage(): string {
    const chips = this.activeFilterChips;
    if (chips.length === 0) {
      return 'Aún no hay productos publicados en el catálogo.';
    }
    const activeSummary = chips.map((chip) => chip.label).join(', ');
    return `Filtros activos: ${activeSummary}. Prueba quitando o ajustando estos filtros para ver más opciones.`;
  }

  get hasActiveFilters(): boolean {
    return this.activeFilterChips.length > 0;
  }

  isPresetColor(val: string): boolean {
    return this.colorSwatches.some((s) => s.value.toLowerCase() === val.toLowerCase());
  }

  ngOnInit(): void {
    this.catalogApi.listCategories({ page: 1, page_size: 50 }).subscribe({
      next: (res) => this.categories.set(res.items),
      error: () => {
        // Categories sidebar degrades gracefully if unavailable while main products error shows banner
      },
    });

    this.querySub = this.route.queryParamMap.subscribe((params) => {
      this.search = params.get('search') ?? '';
      this.categorySlug = params.get('categoria') ?? '';
      this.size = params.get('size') ?? '';
      this.color = params.get('color') ?? '';
      this.minPricePab = params.get('min_price_pab') ?? '';
      this.maxPricePab = params.get('max_price_pab') ?? '';
      this.inStockOnly = params.get('in_stock') === 'true';
      const sortParam = params.get('sort_by') as ProductSortBy | null;
      this.sortBy = sortParam ?? 'newest';
      const parsedPage = Number(params.get('page') ?? '1');
      this.page.set(Number.isFinite(parsedPage) && parsedPage >= 1 ? parsedPage : 1);

      this.fetchProducts();
    });
  }

  ngOnDestroy(): void {
    this.querySub?.unsubscribe();
  }

  selectCategory(slug: string): void {
    this.categorySlug = slug;
    this.applyFilters(1);
  }

  toggleSize(selectedSize: string): void {
    this.size = this.size === selectedSize ? '' : selectedSize;
    this.applyFilters(1);
  }

  clearSizeFilter(): void {
    if (!this.size) {
      return;
    }
    this.size = '';
    this.applyFilters(1);
  }

  clearPriceFilter(): void {
    if (this.minPricePab === '' && this.maxPricePab === '') {
      return;
    }
    this.minPricePab = '';
    this.maxPricePab = '';
    this.applyFilters(1);
  }

  setAvailability(onlyInStock: boolean): void {
    if (this.inStockOnly === onlyInStock) {
      return;
    }
    this.inStockOnly = onlyInStock;
    this.applyFilters(1);
  }

  toggleColorSwatch(selectedColor: string): void {
    this.color =
      this.color.trim().toLowerCase() === selectedColor.toLowerCase() ? '' : selectedColor;
    this.applyFilters(1);
  }

  clearColorFilter(): void {
    if (!this.color.trim() && !this.customColorOpen()) {
      return;
    }
    this.color = '';
    this.customColorOpen.set(false);
    this.applyFilters(1);
  }

  removeFilter(key: 'search' | 'category' | 'size' | 'color' | 'price' | 'inStock'): void {
    switch (key) {
      case 'search':
        this.search = '';
        break;
      case 'category':
        this.categorySlug = '';
        break;
      case 'size':
        this.size = '';
        break;
      case 'color':
        this.color = '';
        this.customColorOpen.set(false);
        break;
      case 'price':
        this.minPricePab = '';
        this.maxPricePab = '';
        break;
      case 'inStock':
        this.inStockOnly = false;
        break;
    }
    this.applyFilters(1);
  }

  applyFilters(targetPage = 1): void {
    this.mobileFiltersOpen.set(false);
    const queryParams: Record<string, string | null> = {
      search: this.search.trim() || null,
      categoria: this.categorySlug || null,
      size: this.size || null,
      color: this.color.trim() || null,
      min_price_pab: this.minPricePab !== '' && this.minPricePab !== null ? String(this.minPricePab) : null,
      max_price_pab: this.maxPricePab !== '' && this.maxPricePab !== null ? String(this.maxPricePab) : null,
      in_stock: this.inStockOnly ? 'true' : null,
      sort_by: this.sortBy !== 'newest' ? this.sortBy : null,
      page: targetPage > 1 ? String(targetPage) : null,
    };

    this.router.navigate([], {
      relativeTo: this.route,
      queryParams,
    });
  }

  clearFilters(): void {
    this.search = '';
    this.categorySlug = '';
    this.size = '';
    this.color = '';
    this.minPricePab = '';
    this.maxPricePab = '';
    this.inStockOnly = false;
    this.sortBy = 'newest';
    this.customColorOpen.set(false);
    this.applyFilters(1);
  }

  goToPage(nextPage: number): void {
    if (nextPage < 1 || nextPage > this.totalPages()) {
      return;
    }
    this.applyFilters(nextPage);
    if (typeof window !== 'undefined') {
      window.scrollTo({ top: 0, behavior: 'smooth' });
    }
  }

  fetchProducts(): void {
    this.loading.set(true);
    this.errorMessage.set(null);

    const query: ProductListQuery = {
      page: this.page(),
      page_size: 12,
      category_slug: this.categorySlug || undefined,
      search: this.search.trim() || undefined,
      size: this.size || undefined,
      color: this.color.trim() || undefined,
      min_price_pab: this.minPricePab !== '' ? this.minPricePab : undefined,
      max_price_pab: this.maxPricePab !== '' ? this.maxPricePab : undefined,
      in_stock: this.inStockOnly ? true : undefined,
      sort_by: this.sortBy,
    };

    this.catalogApi.listProducts(query).subscribe({
      next: (res) => {
        this.products.set(res.items);
        this.total.set(res.total);
        this.totalPages.set(Math.max(res.total_pages, 1));
        this.loading.set(false);
      },
      error: (err) => {
        this.errorMessage.set(this.catalogApi.extractErrorMessage(err));
        this.loading.set(false);
      },
    });
  }
}
