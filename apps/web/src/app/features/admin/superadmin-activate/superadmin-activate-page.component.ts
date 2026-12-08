import { CommonModule } from '@angular/common';
import { Component, OnInit, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { ActivatedRoute, Router, RouterLink } from '@angular/router';
import { AdminApiService } from '../../../core/services/admin-api.service';
import { AuthService } from '../../../core/services/auth.service';

@Component({
  selector: 'app-superadmin-activate-page',
  standalone: true,
  imports: [CommonModule, FormsModule, RouterLink],
  template: `
    <div class="min-h-screen bg-gradient-to-br from-denim-deep via-denim to-[#2c476b] px-4 py-12">
      <main class="mx-auto max-w-md">
        <div class="mb-6 text-center">
          <a routerLink="/" class="inline-flex flex-col items-center">
            <span class="font-editorial text-2xl font-bold tracking-tight text-white">
              La Casa del Jean
            </span>
            <span class="mt-1 text-[11px] font-medium uppercase tracking-[0.18em] text-[#d5c7b7]">
              Activación de Superadministrador
            </span>
          </a>
        </div>

        <div class="rounded-2xl border border-white/15 bg-surface p-6 shadow-2xl sm:p-8">
          <h1 class="font-editorial text-xl font-bold text-denim">
            Definir contraseña de propietario
          </h1>
          <p class="mt-1 text-sm text-ink-secondary">
            Solicita tu enlace de un solo uso por Telegram o pega el token recibido para definir tu contraseña personal.
          </p>

          @if (!successMessage()) {
            <div class="mt-4 rounded-xl border border-denim/20 bg-denim-soft/50 p-3.5">
              <p class="text-xs font-medium text-denim">
                Paso 1: Enviar enlace de un solo uso al Telegram del propietario
              </p>
              <button
                type="button"
                (click)="requestTelegramLink()"
                [disabled]="requestingLink()"
                class="mt-2.5 w-full rounded-xl border border-denim bg-white px-4 py-2.5 text-sm font-semibold text-denim transition-colors hover:bg-denim hover:text-white disabled:cursor-not-allowed disabled:opacity-50"
              >
                {{ requestingLink() ? 'Enviando por Telegram...' : 'Enviarme enlace por Telegram' }}
              </button>
              @if (linkSentMessage()) {
                <p role="status" class="mt-2 text-xs font-medium text-emerald-800">
                  {{ linkSentMessage() }}
                </p>
              }
            </div>
          }

          @if (successMessage()) {
            <div
              role="status"
              class="mt-4 rounded-xl border border-emerald-200 bg-emerald-50 px-3.5 py-2.5 text-sm text-emerald-900"
            >
              {{ successMessage() }}
            </div>
            <a
              routerLink="/superadmin/login"
              class="mt-4 block w-full rounded-xl bg-denim px-4 py-3 text-center text-sm font-semibold text-white transition-colors hover:bg-denim-deep"
            >
              Ir a iniciar sesión en Superadmin
            </a>
          } @else {
            @if (errorMessage()) {
              <div
                role="alert"
                class="mt-4 rounded-xl border border-red-200 bg-red-50 px-3.5 py-2.5 text-sm text-red-800"
              >
                {{ errorMessage() }}
              </div>
            }

            <form (ngSubmit)="onSubmit()" #activateForm="ngForm" class="mt-5 space-y-4" novalidate>
              <div>
                <label for="activation-token" class="mb-1.5 block text-sm font-medium text-denim">
                  Token de activación (DM de Telegram)
                </label>
                <input
                  id="activation-token"
                  name="token"
                  type="text"
                  required
                  minlength="16"
                  [(ngModel)]="token"
                  #tokenModel="ngModel"
                  placeholder="Pega el token o abre el enlace completo"
                  class="w-full rounded-xl border border-border-strong bg-white px-3.5 py-2.5 text-sm text-ink placeholder:text-ink-muted focus:border-denim focus:outline-none"
                />
                @if (tokenModel.invalid && (tokenModel.dirty || tokenModel.touched)) {
                  <p class="mt-1 text-xs text-red-700">
                    El token de un solo uso es obligatorio (solicítalo enviando ACTIVAR SUPERADMIN por DM al bot).
                  </p>
                }
              </div>

              <div>
                <label for="new-password" class="mb-1.5 block text-sm font-medium text-denim">
                  Nueva contraseña (mínimo 12 caracteres)
                </label>
                <input
                  id="new-password"
                  name="password"
                  type="password"
                  required
                  minlength="12"
                  autocomplete="new-password"
                  [(ngModel)]="password"
                  #passwordModel="ngModel"
                  placeholder="••••••••••••"
                  class="w-full rounded-xl border border-border-strong bg-white px-3.5 py-2.5 text-sm text-ink placeholder:text-ink-muted focus:border-denim focus:outline-none"
                />
                @if (passwordModel.invalid && (passwordModel.dirty || passwordModel.touched)) {
                  <p class="mt-1 text-xs text-red-700">
                    La contraseña debe tener al menos 12 caracteres.
                  </p>
                }
              </div>

              <div>
                <label for="confirm-password" class="mb-1.5 block text-sm font-medium text-denim">
                  Confirmar contraseña
                </label>
                <input
                  id="confirm-password"
                  name="confirmPassword"
                  type="password"
                  required
                  minlength="12"
                  autocomplete="new-password"
                  [(ngModel)]="confirmPassword"
                  placeholder="••••••••••••"
                  class="w-full rounded-xl border border-border-strong bg-white px-3.5 py-2.5 text-sm text-ink placeholder:text-ink-muted focus:border-denim focus:outline-none"
                />
              </div>

              <button
                type="submit"
                [disabled]="submitting() || activateForm.invalid"
                class="mt-2 w-full rounded-xl bg-denim px-4 py-3 text-sm font-semibold text-white transition-colors hover:bg-denim-deep disabled:cursor-not-allowed disabled:opacity-50"
              >
                {{ submitting() ? 'Activando cuenta...' : 'Activar cuenta Superadmin' }}
              </button>
            </form>
          }

          <div class="mt-5 border-t border-border pt-4 text-center text-xs text-ink-secondary">
            <a routerLink="/superadmin/login" class="font-semibold text-denim hover:underline">
              ← Volver al inicio de sesión Superadmin
            </a>
          </div>
        </div>
      </main>
    </div>
  `,
})
export class SuperAdminActivatePageComponent implements OnInit {
  token = '';
  password = '';
  confirmPassword = '';
  readonly requestingLink = signal(false);
  readonly linkSentMessage = signal<string | null>(null);
  readonly submitting = signal(false);
  readonly errorMessage = signal<string | null>(null);
  readonly successMessage = signal<string | null>(null);

  constructor(
    private readonly auth: AuthService,
    private readonly adminApi: AdminApiService,
    private readonly route: ActivatedRoute,
    private readonly router: Router
  ) {}

  ngOnInit(): void {
    const queryToken = (this.route.snapshot.queryParamMap.get('token') || '').trim();
    if (queryToken) {
      this.token = queryToken;
    }
  }

  requestTelegramLink(): void {
    this.requestingLink.set(true);
    this.errorMessage.set(null);
    this.linkSentMessage.set(null);
    this.auth.requestSuperAdminTelegramLink().subscribe({
      next: (res) => {
        this.requestingLink.set(false);
        this.linkSentMessage.set(res.message);
      },
      error: (err: unknown) => {
        this.requestingLink.set(false);
        this.errorMessage.set(this.adminApi.extractErrorMessage(err));
      },
    });
  }

  onSubmit(): void {
    const cleanToken = this.token.trim();
    if (cleanToken.length < 16) {
      this.errorMessage.set('El token de activación es inválido o está incompleto.');
      return;
    }
    if (this.password.length < 12) {
      this.errorMessage.set('La contraseña debe tener al menos 12 caracteres.');
      return;
    }
    if (this.password !== this.confirmPassword) {
      this.errorMessage.set('Las contraseñas no coinciden.');
      return;
    }

    this.submitting.set(true);
    this.errorMessage.set(null);

    this.auth.activateSuperAdmin(cleanToken, this.password).subscribe({
      next: (res) => {
        this.submitting.set(false);
        this.password = '';
        this.confirmPassword = '';
        this.token = '';
        this.successMessage.set(
          `Cuenta ${res.email} activada con rol ${res.role}. Ya puedes iniciar sesión con tu nueva contraseña.`
        );
        void this.router.navigate([], { relativeTo: this.route, queryParams: {}, replaceUrl: true });
      },
      error: (err: unknown) => {
        this.submitting.set(false);
        this.errorMessage.set(this.adminApi.extractErrorMessage(err));
      },
    });
  }
}
