package main

import (
	"bytes"
	"context"
	"net/http"
	"net/http/httptest"
	"testing"
	"time"
)

func TestShouldBypass(t *testing.T) {
	gateway := &ProxyGateway{BypassThreshold: defaultBypassThreshold}
	tests := []struct {
		name string
		size int
		want bool
	}{
		{"empty body", 0, true},
		{"under threshold", 15999, true},
		{"at threshold", 16000, true},
		{"over threshold", 16001, false},
		{"large payload", 100000, false},
	}
	for _, tt := range tests {
		t.Run(tt.name, func(t *testing.T) {
			body := make([]byte, tt.size)
			if got := gateway.shouldBypass(body); got != tt.want {
				t.Errorf("shouldBypass(%d bytes) = %v, want %v", tt.size, got, tt.want)
			}
		})
	}
}

func TestShouldBypassHonorsConfiguredThreshold(t *testing.T) {
	gateway := &ProxyGateway{BypassThreshold: 100}
	if !gateway.shouldBypass(make([]byte, 100)) {
		t.Error("expected body at custom threshold to bypass")
	}
	if gateway.shouldBypass(make([]byte, 101)) {
		t.Error("expected body over custom threshold to be compressed")
	}
}

func TestCompressPayloadWorkerDown(t *testing.T) {
	gateway := &ProxyGateway{
		WorkerURL:    "http://127.0.0.1:1", // port 1 is unreachable
		workerClient: &http.Client{Timeout: 50 * time.Millisecond},
	}
	body := []byte(`{"model":"test","messages":[]}`)
	result := gateway.compressPayload(context.Background(), "/v1/compress/anthropic", body)
	if !bytes.Equal(result, body) {
		t.Errorf("fail-open violated: got modified body when worker is down")
	}
}

func TestCompressPayloadWorkerNonOK(t *testing.T) {
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		w.WriteHeader(http.StatusInternalServerError)
	}))
	defer srv.Close()

	gateway := &ProxyGateway{
		WorkerURL:    srv.URL,
		workerClient: &http.Client{},
	}
	body := []byte(`{"model":"test","messages":[]}`)
	result := gateway.compressPayload(context.Background(), "/v1/compress/anthropic", body)
	if !bytes.Equal(result, body) {
		t.Errorf("fail-open violated: got modified body on worker non-200")
	}
}

func TestCompressPayloadInvalidWorkerJSONFallsBack(t *testing.T) {
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		_, _ = w.Write([]byte(`{not-json`))
	}))
	defer srv.Close()

	gateway := &ProxyGateway{
		WorkerURL:    srv.URL,
		workerClient: &http.Client{},
	}
	body := []byte(`{"model":"test","messages":[]}`)
	result := gateway.compressPayload(context.Background(), "/v1/compress/anthropic", body)
	if !bytes.Equal(result, body) {
		t.Errorf("fail-open violated: got modified body on invalid worker JSON")
	}
}

func TestCompressPayloadSuccess(t *testing.T) {
	compressed := []byte(`{"model":"test","messages":[],"compressed":true}`)
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Type", "application/json")
		_, _ = w.Write(compressed)
	}))
	defer srv.Close()

	gateway := &ProxyGateway{
		WorkerURL:    srv.URL,
		workerClient: &http.Client{},
	}
	body := []byte(`{"model":"test","messages":[],"original":true}`)
	result := gateway.compressPayload(context.Background(), "/v1/compress/anthropic", body)
	if !bytes.Equal(result, compressed) {
		t.Errorf("expected compressed body %s, got %s", compressed, result)
	}
}

func TestCompressPayloadForwardsCorrectPath(t *testing.T) {
	var capturedPath string
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		capturedPath = r.URL.Path
		_, _ = w.Write([]byte(`{}`))
	}))
	defer srv.Close()

	gateway := &ProxyGateway{
		WorkerURL:    srv.URL,
		workerClient: &http.Client{},
	}
	body := []byte(`{"model":"test"}`)
	gateway.compressPayload(context.Background(), "/v1/compress/openai", body)
	if capturedPath != "/v1/compress/openai" {
		t.Errorf("expected path /v1/compress/openai, got %s", capturedPath)
	}
}

func TestCompressPayloadSetsContentType(t *testing.T) {
	var capturedContentType string
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		capturedContentType = r.Header.Get("Content-Type")
		_, _ = w.Write([]byte(`{}`))
	}))
	defer srv.Close()

	gateway := &ProxyGateway{
		WorkerURL:    srv.URL,
		workerClient: &http.Client{},
	}
	gateway.compressPayload(context.Background(), "/v1/compress/anthropic", []byte(`{}`))
	if capturedContentType != "application/json" {
		t.Errorf("expected Content-Type application/json, got %s", capturedContentType)
	}
}
