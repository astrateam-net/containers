package snimatch

import (
	"context"
	"net"
	"net/http"
	"strings"
)

type Config struct {
	NotFoundOnMatch bool `json:"notFoundOnMatch,omitempty"`
}

func CreateConfig() *Config {
	return &Config{}
}

type SNIMatch struct {
	next            http.Handler
	notFoundOnMatch bool
}

func New(_ context.Context, next http.Handler, config *Config, _ string) (http.Handler, error) {
	if config == nil {
		config = CreateConfig()
	}
	return &SNIMatch{
		next:            next,
		notFoundOnMatch: config.NotFoundOnMatch,
	}, nil
}

func (m *SNIMatch) ServeHTTP(rw http.ResponseWriter, req *http.Request) {
	if req.TLS != nil && req.TLS.ServerName != "" {
		host := normalizeHost(req.Host)
		sni := strings.TrimSuffix(req.TLS.ServerName, ".")
		if !strings.EqualFold(host, sni) {
			http.Error(rw, http.StatusText(http.StatusMisdirectedRequest), http.StatusMisdirectedRequest)
			return
		}
	}
	if m.notFoundOnMatch {
		http.NotFound(rw, req)
		return
	}
	m.next.ServeHTTP(rw, req)
}

func normalizeHost(hostport string) string {
	host := hostport
	if h, _, err := net.SplitHostPort(hostport); err == nil {
		host = h
	} else if strings.HasPrefix(host, "[") && strings.HasSuffix(host, "]") {
		host = host[1 : len(host)-1]
	}
	return strings.TrimSuffix(host, ".")
}
