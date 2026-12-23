import { describe, expect, it, vi, afterEach } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { pythonBridge } from '../server/pythonBridge';
import { sterlingCatalog } from '../catalog/sterlingCatalog';
import { buildDocDetailSpec, type UnifiedDocDetail } from '../specs/buildDocDetailSpec';
import { App } from '../App';

afterEach(() => {
  vi.restoreAllMocks();
});

describe('Unified Python CLI + SQLite Parity', () => {
  it('returns consistent results across OOB, typo, deprecation, XML, property, REST, UE, and schema', async () => {
    const status = await pythonBridge.status();
    if (!status.available) {
      expect(status.scopes).toContain('auto');
      return;
    }
    expect(status.totalDocs).toBeGreaterThan(5000);

    // 1. "what is the api for modifying item" -> manageItem #1
    const q1 = (await pythonBridge.search({
      query: 'what is the api for modifying item',
      scope: 'auto',
    })) as { results: Array<{ identifier: string; deprecated: boolean }> };
    expect(q1.results[0].identifier).toBe('manageItem');

    // 2. "API to update inentory" (typo tolerance) -> adjustInventory #1
    const q2 = (await pythonBridge.search({
      query: 'API to update inentory',
      scope: 'auto',
    })) as { results: Array<{ identifier: string }> };
    expect(q2.results[0].identifier).toBe('adjustInventory');

    // 2b. "api to update shipment" -> changeShipment #1
    const qShip = (await pythonBridge.search({
      query: 'api to update shipment',
      scope: 'auto',
    })) as { results: Array<{ identifier: string }> };
    expect(qShip.results[0].identifier).toBe('changeShipment');

    // 3. "input XML for adjustInventory" -> schema + detail with actual Input XML and output: null
    const q3 = (await pythonBridge.search({
      query: 'input XML for adjustInventory',
      scope: 'auto',
    })) as { results: Array<{ identifier: string; apiScope: string }>; preferredTab: string };
    expect(q3.preferredTab).toBe('input');
    expect(q3.results[0].apiScope).toBe('schema');

    const adjustDetail = (await pythonBridge.detail(
      'api_javadocs/com/yantra/api/inv/adjustInventory.html',
    )) as UnifiedDocDetail;
    expect(adjustDetail.artifacts.input?.xmlContent).toContain('<Items>');
    expect(adjustDetail.artifacts.output).toBeNull();

    // 4. Property, REST, UE, Schema scopes via slash commands
    const propRes = (await pythonBridge.search({
      query: '/property bulk sender',
    })) as { results: Array<{ kind: string; identifier: string }> };
    expect(propRes.results[0].kind).toBe('property');

    const restRes = (await pythonBridge.search({
      query: '/rest order audit',
    })) as { results: Array<{ kind: string }> };
    expect(restRes.results[0].kind).toBe('rest');

    const ueRes = (await pythonBridge.search({
      query: '/ue validate external promotions',
    })) as { results: Array<{ apiScope: string; identifier: string }> };
    expect(ueRes.results[0].apiScope).toBe('ue');
    expect(ueRes.results[0].identifier).toBe('YFSValidateExternalPromotionsUE');

    const schemaRes = (await pythonBridge.search({
      query: '/schema adjustInventory',
    })) as { results: Array<{ apiScope: string }> };
    expect(schemaRes.results[0].apiScope).toBe('schema');
  }, 45000);
});

describe('json-render Unified Docs Spec', () => {
  it('registers unified components and builds honest specs for API vs REST/Property', async () => {
    expect(sterlingCatalog.componentNames).toEqual(
      expect.arrayContaining([
        'DocHeader',
        'DeprecationBanner',
        'DocSummary',
        'XmlReferencePanel',
        'SchemaCodeBlock',
        'SourceNote',
      ]),
    );

    const status = await pythonBridge.status();
    if (!status.available) return;

    const adjustDetail = (await pythonBridge.detail(
      'api_javadocs/com/yantra/api/inv/adjustInventory.html',
    )) as UnifiedDocDetail;
    const spec = buildDocDetailSpec(adjustDetail, true);
    expect(spec.elements['doc-xml-panel'].props.output).toBeNull();
  });
});

describe('App Search-First Unified UI', () => {
  it('renders scope pills, autofocuses search, and displays json-render API detail', async () => {
    const adjustDetail: UnifiedDocDetail = {
      doc: {
        id: 'api_javadocs/com/yantra/api/inv/adjustInventory.html',
        kind: 'api',
        apiScope: 'oob',
        packageName: 'com.yantra.api.inv',
        identifier: 'adjustInventory',
        title: 'adjustInventory',
        path: 'api_javadocs/com/yantra/api/inv/adjustInventory.html',
        description: 'The adjustInventory API updates inventory data for a specific SupplyType.',
        deprecated: false,
        deprecationNote: null,
        replacementName: null,
        replacementPath: null,
        schemaContent: null,
      },
      artifacts: {
        input: {
          kind: 'input',
          schemaHtmlPath: 'api_javadocs/XSD/HTML/YFS_adjustInventory_input.html',
          xmlPath: 'api_javadocs/XML/YFS_adjustInventory_input.xml',
          xmlContent: '<Items><Item ItemID="Required" /></Items>',
          xsdPath: null,
          dtdPath: null,
          dtdContent: null,
          schemaSummary: null,
        },
        output: null,
        error: null,
      },
    };

    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) => {
        const url = String(input);
        if (url.includes('/api/xapidocs/status')) {
          return new Response(
            JSON.stringify({
              available: true,
              docsRoot: 'D:\\xapidocs',
              version: null,
              totalDocs: 9000,
              systemOneConfigured: false,
              slashCommands: [{ name: '/property', usage: '/property <q>', description: 'Properties' }],
            }),
            { status: 200 },
          );
        }
        if (url.includes('/api/xapidocs/search')) {
          return new Response(
            JSON.stringify({
              results: [
                {
                  id: 'api_javadocs/com/yantra/api/inv/adjustInventory.html',
                  kind: 'api',
                  apiScope: 'oob',
                  packageName: 'com.yantra.api.inv',
                  identifier: 'adjustInventory',
                  title: 'adjustInventory',
                  path: 'api_javadocs/com/yantra/api/inv/adjustInventory.html',
                  snippet: 'The adjustInventory API updates inventory data.',
                  deprecated: false,
                  deprecationNote: null,
                  replacementName: null,
                },
              ],
              preferredTab: 'input',
              latencyMs: 3,
              scopeUsed: 'oob',
            }),
            { status: 200 },
          );
        }
        if (url.includes('/api/xapidocs/doc')) {
          return new Response(JSON.stringify(adjustDetail), { status: 200 });
        }
        return new Response('{}', { status: 404 });
      }),
    );

    render(<App />);

    const searchInput = screen.getByLabelText('Search Sterling OMS documentation');
    expect(document.activeElement).toBe(searchInput);

    expect(screen.getByRole('button', { name: 'OOB API' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'User Exit' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Property' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'REST' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Schema' })).toBeInTheDocument();

    fireEvent.change(searchInput, { target: { value: 'input XML for adjustInventory' } });

    await waitFor(() => {
      expect(screen.getByRole('heading', { name: 'adjustInventory' })).toBeInTheDocument();
      expect(screen.getByText(/No Output XML \(returns null\)/i)).toBeInTheDocument();
      expect(screen.getByLabelText('XML content')).toHaveTextContent('<Items>');
    });
  });

  it('ignores stale initial search responses when a newer query resolves first', async () => {
    let resolveInitial!: (r: Response) => void;
    const initialPromise = new Promise<Response>((res) => {
      resolveInitial = res;
    });

    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input);
        if (url.includes('/api/xapidocs/status')) {
          return new Response(
            JSON.stringify({
              available: true,
              docsRoot: 'D:\\xapidocs',
              version: null,
              totalDocs: 16701,
              systemOneConfigured: false,
              slashCommands: [],
            }),
            { status: 200 },
          );
        }
        if (url.includes('/api/xapidocs/search')) {
          const body = JSON.parse(String(init?.body || '{}')) as { query?: string };
          if (!body.query) {
            return initialPromise;
          }
          return new Response(
            JSON.stringify({
              results: [
                {
                  id: 'api_javadocs/com/yantra/api/ydm/changeShipment.html',
                  kind: 'api',
                  apiScope: 'oob',
                  packageName: 'com.yantra.api.ydm',
                  identifier: 'changeShipment',
                  title: 'changeShipment',
                  path: 'api_javadocs/com/yantra/api/ydm/changeShipment.html',
                  snippet: 'The changeShipment API updates a shipment.',
                  deprecated: false,
                  deprecationNote: null,
                  replacementName: null,
                },
              ],
              preferredTab: null,
              latencyMs: 12,
              scopeUsed: 'oob',
            }),
            { status: 200 },
          );
        }
        if (url.includes('/api/xapidocs/doc')) {
          return new Response(
            JSON.stringify({
              doc: {
                id: 'api_javadocs/com/yantra/api/ydm/changeShipment.html',
                kind: 'api',
                apiScope: 'oob',
                packageName: 'com.yantra.api.ydm',
                identifier: 'changeShipment',
                title: 'changeShipment',
                path: 'api_javadocs/com/yantra/api/ydm/changeShipment.html',
                description: 'The changeShipment API updates a shipment.',
                deprecated: false,
                deprecationNote: null,
                replacementName: null,
                replacementPath: null,
                schemaContent: null,
              },
              artifacts: { input: null, output: null, error: null },
            }),
            { status: 200 },
          );
        }
        return new Response('{}', { status: 404 });
      }),
    );

    render(<App />);
    const searchInput = screen.getByLabelText('Search Sterling OMS documentation');

    fireEvent.change(searchInput, { target: { value: 'api to update shipment' } });

    await waitFor(() => {
      expect(screen.getByRole('heading', { name: 'changeShipment' })).toBeInTheDocument();
    });

    // Now resolve the slow initial empty-query response with alphabetical results
    resolveInitial(
      new Response(
        JSON.stringify({
          results: [
            {
              id: 'api_javadocs/com/yantra/api/omp/order/acceptOrderLineReservation.html',
              kind: 'api',
              apiScope: 'oob',
              packageName: 'com.yantra.api.omp.order',
              identifier: 'acceptOrderLineReservation',
              title: 'acceptOrderLineReservation',
              path: 'api_javadocs/com/yantra/api/omp/order/acceptOrderLineReservation.html',
              snippet: 'Alphabetical initial result',
              deprecated: false,
              deprecationNote: null,
              replacementName: null,
            },
          ],
          preferredTab: null,
          latencyMs: 980,
          scopeUsed: 'auto',
        }),
        { status: 200 },
      ),
    );

    // Must still show changeShipment, NOT acceptOrderLineReservation
    await waitFor(() => {
      expect(screen.getByRole('heading', { name: 'changeShipment' })).toBeInTheDocument();
      expect(screen.queryByText('acceptOrderLineReservation')).not.toBeInTheDocument();
    });
  });
});
