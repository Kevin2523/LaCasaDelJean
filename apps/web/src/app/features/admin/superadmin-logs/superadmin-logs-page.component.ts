import { CommonModule } from '@angular/common';
import { Component, OnInit, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { RouterLink } from '@angular/router';
import {
  ServiceLog,
  ServiceLogLevel,
  ServiceLogRetentionInfo,
  ServiceLogSource,
  SuperAdminOverview,
} from '../../../core/models/admin.models';
import { AdminApiService } from '../../../core/services/admin-api.service';

@Component({
  selector: 'app-superadmin-logs-page',
  standalone: true,
  imports: [CommonModule, FormsModule, RouterLink],
  template: `
    <div class="mx-auto max-w-[1280px] space-y-6">
      <!-- Page Header -->
      <div class="flex flex-wrap items-end justify-between gap-4">
        <div>
          <p class="text-xs font-semibold uppercase tracking-[0.16em] text-terracotta">
            Superadministrador · Observabilidad
          </p>
          <h1 class="mt-1 font-editorial text-2xl font-bold text-denim sm:text-3xl">
            Logs del Agente Hermes y Puente MCP
          </h1>
          <p class="mt-1 text-sm text-ink-secondary">
            Registro persistente y redactado de actividad de Hermes, puente MCP e intercambios internos.
          </p>
        </div>

        <div class="flex flex-wrap gap-2">
          <a
            routerLink="/superadmin/inventario"
            class="rounded-xl border border-border-strong bg-white px-4 py-2 text-xs font-semibold text-denim hover:bg-denim-soft"
          >
            Gestionar productos
          </a>
          <button
            type="button"
            (click)="refreshAll()"
            class="rounded-xl bg-denim px-4 py-2 text-xs font-semibold text-white hover:bg-denim-deep"
          >
            Actualizar
          </button>
        </div>
      </div>

      <!-- KPI Overview -->
      @if (overview(); as ov) {
        <section aria-label="Resumen de plataforma" class="grid grid-cols-2 gap-3 sm:grid-cols-5 sm:gap-4">
          <div class="rounded-2xl border border-border bg-surface p-4">
            <p class="text-xs font-medium text-ink-secondary">Productos activos</p>
            <p class="mt-1 font-editorial text-2xl font-bold text-denim">
              {{ ov.published_products }}
              <span class="text-xs font-normal text-ink-muted">/ {{ ov.total_products }}</span>
            </p>
          </div>
          <div class="rounded-2xl border border-border bg-surface p-4">
            <p class="text-xs font-medium text-ink-secondary">Logs Hermes</p>
            <p class="mt-1 font-editorial text-2xl font-bold text-denim">{{ ov.hermes_logs_total }}</p>
          </div>
          <div class="rounded-2xl border border-border bg-surface p-4">
            <p class="text-xs font-medium text-ink-secondary">Logs MCP</p>
            <p class="mt-1 font-editorial text-2xl font-bold text-denim">{{ ov.mcp_logs_total }}</p>
          </div>
          <div class="rounded-2xl border border-border bg-surface p-4">
            <p class="text-xs font-medium text-ink-secondary">Errores (24h)</p>
            <p
              class="mt-1 font-editorial text-2xl font-bold"
              [ngClass]="ov.error_logs_24h > 0 ? 'text-red-700' : 'text-emerald-700'"
            >
              {{ ov.error_logs_24h }}
            </p>
          </div>
          <div class="rounded-2xl border border-border bg-surface p-4">
            <p class="text-xs font-medium text-ink-secondary">Eventos auditoría</p>
            <p class="mt-1 font-editorial text-2xl font-bold text-denim">{{ ov.audit_events_total }}</p>
          </div>
        </section>
      }

      <!-- Retention & Scope Banner -->
      @if (retention(); as ret) {
        <section
          aria-label="Alcance histórico y retención"
          class="rounded-2xl border border-denim/20 bg-denim-soft/60 px-4 py-3 text-xs text-denim"
        >
          <p class="font-semibold">
            Alcance histórico y retención ({{ ret.retention_days }} días · {{ ret.storage_backend | uppercase }})
          </p>
          <p class="mt-0.5 text-ink-secondary">
            {{ ret.historical_scope_note }} Tokens, contraseñas, cookies, JWTs y fotos en base64 se redactan automáticamente antes de mostrarse.
          </p>
        </section>
      }

      <!-- Filters -->
      <section class="rounded-2xl border border-border bg-surface p-4">
        <form (ngSubmit)="loadLogs(1)" class="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-6">
          <div>
            <label for="log-source" class="mb-1 block text-xs font-medium text-ink-secondary">Origen</label>
            <select
              id="log-source"
              name="source"
              [(ngModel)]="sourceFilter"
              (change)="loadLogs(1)"
              class="w-full rounded-xl border border-border-strong bg-white px-3 py-2 text-sm text-ink"
            >
              <option value="">Todos (Hermes + MCP)</option>
              <option value="hermes">hermes</option>
              <option value="mcp">mcp</option>
              <option value="api">api</option>
            </select>
          </div>

          <div>
            <label for="log-level" class="mb-1 block text-xs font-medium text-ink-secondary">Nivel</label>
            <select
              id="log-level"
              name="level"
              [(ngModel)]="levelFilter"
              (change)="loadLogs(1)"
              class="w-full rounded-xl border border-border-strong bg-white px-3 py-2 text-sm text-ink"
            >
              <option value="">Todos</option>
              <option value="INFO">INFO</option>
              <option value="WARNING">WARNING</option>
              <option value="ERROR">ERROR</option>
            </select>
          </div>

          <div>
            <label for="log-event-type" class="mb-1 block text-xs font-medium text-ink-secondary">Tipo de evento</label>
            <input
              id="log-event-type"
              name="event_type"
              type="text"
              [(ngModel)]="eventTypeFilter"
              placeholder="Ej: hermes_mcp_request"
              class="w-full rounded-xl border border-border-strong bg-white px-3 py-2 text-sm text-ink"
            />
          </div>

          <div>
            <label for="log-search" class="mb-1 block text-xs font-medium text-ink-secondary">Buscar</label>
            <input
              id="log-search"
              name="search"
              type="search"
              [(ngModel)]="searchFilter"
              placeholder="Mensaje o Request ID"
              class="w-full rounded-xl border border-border-strong bg-white px-3 py-2 text-sm text-ink"
            />
          </div>

          <div>
            <label for="log-date-from" class="mb-1 block text-xs font-medium text-ink-secondary">Desde</label>
            <input
              id="log-date-from"
              name="date_from"
              type="datetime-local"
              [(ngModel)]="dateFromFilter"
              class="w-full rounded-xl border border-border-strong bg-white px-3 py-2 text-sm text-ink"
            />
          </div>

          <div class="flex items-end gap-2">
            <button
              type="submit"
              class="flex-1 rounded-xl bg-denim px-4 py-2 text-sm font-semibold text-white hover:bg-denim-deep"
            >
              Filtrar
            </button>
            <button
              type="button"
              (click)="resetFilters()"
              class="rounded-xl border border-border-strong bg-white px-3 py-2 text-sm text-ink-secondary hover:bg-cream-warm"
            >
              Limpiar
            </button>
          </div>
        </form>
      </section>

      @if (errorMessage(); as err) {
        <div role="alert" class="rounded-xl border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-800">
          {{ err }}
        </div>
      }

      <!-- Logs Table -->
      <section class="overflow-hidden rounded-2xl border border-border bg-surface">
        @if (loading()) {
          <div class="p-8 text-center text-sm text-ink-secondary">Cargando logs operativos...</div>
        } @else if (logs().length === 0) {
          <div class="p-8 text-center text-sm text-ink-secondary">
            No se encontraron registros para los filtros seleccionados.
          </div>
        } @else {
          <div class="overflow-x-auto">
            <table class="w-full min-w-[860px] border-collapse text-left text-xs">
              <thead class="border-b border-border bg-cream-warm/70 font-semibold uppercase tracking-wider text-ink-secondary">
                <tr>
                  <th class="px-4 py-3">Fecha</th>
                  <th class="px-4 py-3">Origen</th>
                  <th class="px-4 py-3">Nivel</th>
                  <th class="px-4 py-3">Evento</th>
                  <th class="px-4 py-3">Mensaje (redactado)</th>
                  <th class="px-4 py-3">Request / Actor</th>
                  <th class="px-4 py-3 text-right">Detalle</th>
                </tr>
              </thead>
              <tbody class="divide-y divide-border">
                @for (log of logs(); track log.id) {
                  <tr class="hover:bg-cream/60">
                    <td class="whitespace-nowrap px-4 py-3 font-mono text-ink-secondary">
                      {{ log.created_at | date:'yyyy-MM-dd HH:mm:ss' }}
                    </td>
                    <td class="px-4 py-3">
                      <span
                        class="inline-flex rounded-full px-2.5 py-0.5 font-semibold"
                        [ngClass]="{
                          'bg-denim text-white': log.source === 'hermes',
                          'bg-terracotta-soft text-terracotta': log.source === 'mcp',
                          'bg-slate-200 text-slate-700': log.source === 'api'
                        }"
                      >
                        {{ log.source }}
                      </span>
                    </td>
                    <td class="px-4 py-3">
                      <span
                        class="inline-flex rounded-full px-2.5 py-0.5 font-semibold"
                        [ngClass]="{
                          'bg-emerald-100 text-emerald-800': log.level === 'INFO',
                          'bg-amber-100 text-amber-800': log.level === 'WARNING',
                          'bg-red-100 text-red-800': log.level === 'ERROR'
                        }"
                      >
                        {{ log.level }}
                      </span>
                    </td>
                    <td class="px-4 py-3 font-mono font-semibold text-denim">{{ log.event_type }}</td>
                    <td class="max-w-[360px] break-words px-4 py-3 text-ink">{{ log.message }}</td>
                    <td class="px-4 py-3 font-mono text-ink-muted">
                      <div>{{ log.request_id || '—' }}</div>
                      @if (log.actor_telegram_id) {
                        <div class="text-[11px]">TG: {{ log.actor_telegram_id }}</div>
                      }
                    </td>
                    <td class="px-4 py-3 text-right">
                      <button
                        type="button"
                        (click)="toggleDetails(log.id)"
                        class="rounded-lg border border-border-strong bg-white px-2.5 py-1 font-medium text-denim hover:bg-denim-soft"
                      >
                        {{ expandedId() === log.id ? 'Ocultar' : 'Ver JSON' }}
                      </button>
                    </td>
                  </tr>
                  @if (expandedId() === log.id) {
                    <tr class="bg-cream-warm/40">
                      <td colspan="7" class="px-4 py-3">
                        <pre class="overflow-x-auto rounded-xl border border-border bg-white p-3 font-mono text-[11px] text-ink">{{ log.details | json }}</pre>
                      </td>
                    </tr>
                  }
                }
              </tbody>
            </table>
          </div>

          <!-- Pagination -->
          @if (totalPages() > 1) {
            <div class="flex items-center justify-between border-t border-border px-4 py-3 text-xs text-ink-secondary">
              <span>Página {{ page() }} de {{ totalPages() }} ({{ total() }} registros)</span>
              <div class="flex gap-2">
                <button
                  type="button"
                  [disabled]="page() <= 1"
                  (click)="loadLogs(page() - 1)"
                  class="rounded-lg border border-border-strong bg-white px-3 py-1.5 font-medium disabled:opacity-40"
                >
                  Anterior
                </button>
                <button
                  type="button"
                  [disabled]="page() >= totalPages()"
                  (click)="loadLogs(page() + 1)"
                  class="rounded-lg border border-border-strong bg-white px-3 py-1.5 font-medium disabled:opacity-40"
                >
                  Siguiente
                </button>
              </div>
            </div>
          }
        }
      </section>
    </div>
  `,
})
export class SuperAdminLogsPageComponent implements OnInit {
  readonly logs = signal<ServiceLog[]>([]);
  readonly overview = signal<SuperAdminOverview | null>(null);
  readonly retention = signal<ServiceLogRetentionInfo | null>(null);
  readonly loading = signal(false);
  readonly errorMessage = signal<string | null>(null);
  readonly expandedId = signal<string | null>(null);

  readonly page = signal(1);
  readonly totalPages = signal(1);
  readonly total = signal(0);

  sourceFilter: '' | ServiceLogSource = '';
  levelFilter: '' | ServiceLogLevel = '';
  eventTypeFilter = '';
  searchFilter = '';
  dateFromFilter = '';

  constructor(private readonly adminApi: AdminApiService) {}

  ngOnInit(): void {
    this.refreshAll();
  }

  refreshAll(): void {
    this.loadOverview();
    this.loadLogs(this.page());
  }

  loadOverview(): void {
    this.adminApi.getSuperAdminOverview().subscribe({
      next: (ov) => {
        this.overview.set(ov);
        this.retention.set(ov.retention);
      },
      error: (err: unknown) => {
        this.errorMessage.set(this.adminApi.extractErrorMessage(err));
      },
    });
  }

  loadLogs(targetPage: number): void {
    this.loading.set(true);
    this.errorMessage.set(null);

    const dateFromIso = this.dateFromFilter ? new Date(this.dateFromFilter).toISOString() : undefined;

    this.adminApi
      .listServiceLogs({
        source: this.sourceFilter || undefined,
        level: this.levelFilter || undefined,
        event_type: this.eventTypeFilter.trim() || undefined,
        search: this.searchFilter.trim() || undefined,
        date_from: dateFromIso,
        page: targetPage,
        page_size: 25,
      })
      .subscribe({
        next: (res) => {
          this.logs.set(res.items);
          this.page.set(res.page);
          this.totalPages.set(res.total_pages);
          this.total.set(res.total);
          this.retention.set(res.retention);
          this.loading.set(false);
        },
        error: (err: unknown) => {
          this.loading.set(false);
          this.errorMessage.set(this.adminApi.extractErrorMessage(err));
        },
      });
  }

  resetFilters(): void {
    this.sourceFilter = '';
    this.levelFilter = '';
    this.eventTypeFilter = '';
    this.searchFilter = '';
    this.dateFromFilter = '';
    this.loadLogs(1);
  }

  toggleDetails(logId: string): void {
    this.expandedId.update((curr) => (curr === logId ? null : logId));
  }
}
