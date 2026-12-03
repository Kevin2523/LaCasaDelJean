import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';
import { API_BASE_URL } from '../../../core/config/api-config';
import { SuperAdminLogsPageComponent } from './superadmin-logs-page.component';

describe('SuperAdminLogsPageComponent', () => {
  let component: SuperAdminLogsPageComponent;
  let httpMock: HttpTestingController;

  beforeEach(() => {
    TestBed.configureTestingModule({
      imports: [SuperAdminLogsPageComponent],
      providers: [
        provideHttpClient(),
        provideHttpClientTesting(),
        provideRouter([]),
        { provide: API_BASE_URL, useValue: '' },
      ],
    });
    const fixture = TestBed.createComponent(SuperAdminLogsPageComponent);
    component = fixture.componentInstance;
    httpMock = TestBed.inject(HttpTestingController);
  });

  afterEach(() => {
    httpMock.verify();
  });

  it('loads overview and redacted Hermes/MCP logs and toggles details', () => {
    component.ngOnInit();

    httpMock.expectOne('/api/v1/superadmin/overview').flush({
      total_products: 10,
      published_products: 8,
      draft_products: 1,
      archived_products: 1,
      service_logs_total: 2,
      hermes_logs_total: 1,
      mcp_logs_total: 1,
      error_logs_24h: 0,
      audit_events_total: 5,
      retention: {
        retention_days: 30,
        storage_backend: 'postgresql',
        historical_scope_note: 'Persistencia en PostgreSQL.',
      },
    });

    const logsReq = httpMock.expectOne(
      (req) => req.url === '/api/v1/superadmin/logs' && req.params.get('page') === '1'
    );
    logsReq.flush({
      items: [
        {
          id: 'log-1',
          source: 'hermes',
          level: 'INFO',
          event_type: 'hermes_mcp_request',
          message: 'Solicitud Hermes -> MCP POST /mcp (HTTP 200)',
          actor_telegram_id: 5934098780,
          actor_user_id: null,
          request_id: 'req-1',
          details: { password: '[REDACTED]', tool: 'search_products' },
          created_at: '2026-12-03T15:00:00Z',
        },
      ],
      total: 1,
      page: 1,
      page_size: 25,
      total_pages: 1,
      retention: {
        retention_days: 30,
        storage_backend: 'postgresql',
        historical_scope_note: 'Persistencia en PostgreSQL.',
      },
    });

    expect(component.overview()?.hermes_logs_total).toBe(1);
    expect(component.logs().length).toBe(1);
    expect(component.expandedId()).toBeNull();
    component.toggleDetails('log-1');
    expect(component.expandedId()).toBe('log-1');
  });
});
