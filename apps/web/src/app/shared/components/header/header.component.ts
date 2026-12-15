import { CommonModule } from '@angular/common';
import { Component, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { Router, RouterLink } from '@angular/router';

@Component({
  selector: 'app-header',
  standalone: true,
  imports: [CommonModule, FormsModule, RouterLink],
  template: `
    <a
      href="#contenido-principal"
      class="sr-only focus:not-sr-only focus:fixed focus:top-3 focus:left-4 focus:z-50 focus:rounded-lg focus:bg-denim focus:px-4 focus:py-2 focus:text-sm focus:font-medium focus:text-white"
    >
      Saltar al contenido principal
    </a>

    <!-- Main Sticky Header -->
    <header class="sticky top-0 z-40 border-b border-border bg-white/95 backdrop-blur-md">
      <div class="mx-auto flex min-h-[74px] max-w-[1360px] items-center justify-between gap-4 px-4 md:px-8">
        <!-- Provisional Wordmark -->
        <a
          routerLink="/"
          class="group inline-flex shrink-0 flex-col leading-none focus-visible:rounded-md"
          aria-label="La Casa del Jean — Ir al catálogo"
        >
          <svg
            class="mb-0.5 h-[11px] w-[56px] text-terracotta transition-transform group-hover:-translate-y-0.5"
            viewBox="0 0 64 14"
            fill="none"
            aria-hidden="true"
          >
            <path
              d="M3 12L32 2L61 12"
              stroke="currentColor"
              stroke-width="2.2"
              stroke-linecap="round"
              stroke-linejoin="round"
            />
          </svg>
          <span class="font-editorial text-[1.35rem] font-bold tracking-tight text-denim sm:text-[1.5rem]">
            La Casa del Jean
          </span>
          <span class="mt-0.5 text-[10px] font-medium uppercase tracking-[0.16em] text-ink-secondary">
            Denim &amp; Vestuario
          </span>
        </a>

        <!-- Quick Search (Desktop) -->
        <form
          (ngSubmit)="onSearchSubmit()"
          role="search"
          class="hidden w-full max-w-xs md:block lg:max-w-sm"
        >
          <label for="header-search" class="sr-only">Buscar prendas</label>
          <div class="relative w-full">
            <svg
              class="pointer-events-none absolute left-3.5 top-1/2 h-4 w-4 -translate-y-1/2 text-ink-muted"
              fill="none"
              viewBox="0 0 24 24"
              stroke="currentColor"
              stroke-width="2"
              aria-hidden="true"
            >
              <path stroke-linecap="round" stroke-linejoin="round" d="m21 21-4.35-4.35m0 0A7.5 7.5 0 1 0 5.65 5.65a7.5 7.5 0 0 0 11 11Z" />
            </svg>
            <input
              id="header-search"
              name="q"
              type="search"
              [(ngModel)]="searchTerm"
              placeholder="Buscar jeans, zapatillas, SKU..."
              class="w-full rounded-full border border-border bg-surface py-2 pl-10 pr-4 text-sm text-ink placeholder:text-ink-muted focus:border-denim focus:bg-white focus:outline-none"
            />
          </div>
        </form>

        <!-- Mobile Search Toggle Button -->
        <div class="flex items-center md:hidden">
          <button
            type="button"
            (click)="toggleMobileSearch()"
            [attr.aria-expanded]="mobileSearchOpen()"
            aria-controls="mobile-search-panel"
            aria-label="Buscar productos"
            class="inline-flex items-center justify-center rounded-full border border-border bg-surface p-2.5 text-denim transition-colors hover:bg-cream-warm"
          >
            @if (mobileSearchOpen()) {
              <svg class="h-5 w-5" fill="none" viewBox="0 0 24 24" stroke="currentColor" stroke-width="2" aria-hidden="true">
                <path stroke-linecap="round" stroke-linejoin="round" d="M6 18 18 6M6 6l12 12" />
              </svg>
            } @else {
              <svg class="h-5 w-5" fill="none" viewBox="0 0 24 24" stroke="currentColor" stroke-width="2" aria-hidden="true">
                <path stroke-linecap="round" stroke-linejoin="round" d="m21 21-4.35-4.35m0 0A7.5 7.5 0 1 0 5.65 5.65a7.5 7.5 0 0 0 11 11Z" />
              </svg>
            }
          </button>
        </div>
      </div>

      <!-- Mobile Search Panel -->
      @if (mobileSearchOpen()) {
        <div id="mobile-search-panel" class="border-t border-border bg-surface px-4 py-3 md:hidden">
          <form (ngSubmit)="onSearchSubmit()" role="search">
            <label for="mobile-search" class="sr-only">Buscar prendas</label>
            <div class="flex gap-2">
              <input
                id="mobile-search"
                name="mq"
                type="search"
                [(ngModel)]="searchTerm"
                placeholder="Buscar jeans, zapatillas, SKU..."
                class="flex-1 rounded-full border border-border-strong bg-white px-4 py-2 text-sm text-ink placeholder:text-ink-muted focus:border-denim focus:outline-none"
              />
              <button
                type="submit"
                class="rounded-full bg-denim px-4 py-2 text-sm font-medium text-white transition-colors hover:bg-denim-deep"
              >
                Buscar
              </button>
            </div>
          </form>
        </div>
      }
    </header>
  `,
})
export class HeaderComponent {
  readonly mobileSearchOpen = signal(false);
  searchTerm = '';

  constructor(private readonly router: Router) {}

  toggleMobileSearch(): void {
    this.mobileSearchOpen.update((open) => !open);
  }

  closeMobileSearch(): void {
    this.mobileSearchOpen.set(false);
  }

  onSearchSubmit(): void {
    const q = this.searchTerm.trim();
    this.closeMobileSearch();
    this.router.navigate(['/'], {
      queryParams: q ? { search: q } : {},
    });
  }
}
