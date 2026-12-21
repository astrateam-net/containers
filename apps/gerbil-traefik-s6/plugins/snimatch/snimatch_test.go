package snimatch

import (
	"context"
	"crypto/tls"
	"net/http"
	"net/http/httptest"
	"testing"
)

func TestSNIMatch(t *testing.T) {
	t.Parallel()

	okHandler := http.HandlerFunc(func(rw http.ResponseWriter, _ *http.Request) {
		rw.WriteHeader(http.StatusOK)
	})

	cases := []struct {
		name            string
		notFoundOnMatch bool
		sni             string
		hasTLS          bool
		host            string
		wantStatus      int
	}{
		{
			name:       "exact match passes through",
			hasTLS:     true,
			sni:        "connect.aios.astrateam.net",
			host:       "connect.aios.astrateam.net",
			wantStatus: http.StatusOK,
		},
		{
			name:       "case-insensitive match with explicit port and trailing dot passes through",
			hasTLS:     true,
			sni:        "connect.aios.astrateam.net.",
			host:       "Connect.AIOS.AstraTeam.Net.:443",
			wantStatus: http.StatusOK,
		},
		{
			name:       "coalesced subdomain on apex SNI returns 421",
			hasTLS:     true,
			sni:        "connect.aios.astrateam.net",
			host:       "prod-a.connect.aios.astrateam.net",
			wantStatus: http.StatusMisdirectedRequest,
		},
		{
			name:       "coalesced sibling subdomain with port returns 421",
			hasTLS:     true,
			sni:        "prod-a.connect.aios.astrateam.net",
			host:       "prod-b.connect.aios.astrateam.net:443",
			wantStatus: http.StatusMisdirectedRequest,
		},
		{
			name:            "fallback router returns 421 on SNI mismatch",
			notFoundOnMatch: true,
			hasTLS:          true,
			sni:             "connect.aios.astrateam.net",
			host:            "prod-b.connect.aios.astrateam.net",
			wantStatus:      http.StatusMisdirectedRequest,
		},
		{
			name:            "fallback router returns 404 when SNI matches unknown host",
			notFoundOnMatch: true,
			hasTLS:          true,
			sni:             "missing.astrateam.net",
			host:            "missing.astrateam.net",
			wantStatus:      http.StatusNotFound,
		},
		{
			name:       "plain HTTP without TLS passes through",
			hasTLS:     false,
			host:       "connect.aios.astrateam.net",
			wantStatus: http.StatusOK,
		},
		{
			name:       "TLS without SNI passes through",
			hasTLS:     true,
			sni:        "",
			host:       "10.3.0.11:8443",
			wantStatus: http.StatusOK,
		},
		{
			name:            "fallback router returns 404 without TLS",
			notFoundOnMatch: true,
			hasTLS:          false,
			host:            "missing.astrateam.net",
			wantStatus:      http.StatusNotFound,
		},
	}

	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()

			cfg := CreateConfig()
			cfg.NotFoundOnMatch = tc.notFoundOnMatch

			h, err := New(context.Background(), okHandler, cfg, "snimatch")
			if err != nil {
				t.Fatalf("New() error = %v", err)
			}

			target := "http://example.invalid/"
			if tc.hasTLS {
				target = "https://example.invalid/"
			}
			req := httptest.NewRequest(http.MethodGet, target, nil)
			req.Host = tc.host
			if tc.hasTLS {
				req.TLS = &tls.ConnectionState{ServerName: tc.sni}
			} else {
				req.TLS = nil
			}

			rr := httptest.NewRecorder()
			h.ServeHTTP(rr, req)

			if rr.Code != tc.wantStatus {
				t.Errorf("status = %d, want %d (body: %q)", rr.Code, tc.wantStatus, rr.Body.String())
			}
		})
	}
}
