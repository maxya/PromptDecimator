package main

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"io"
	"log"
	"log/slog"
	"net/http"
	"net/http/httputil"
	"net/url"
	"os"
	"strconv"
	"time"
)

const (
	anthropicUpstream      = "https://api.anthropic.com"
	openaiUpstream         = "https://api.openai.com"
	defaultBypassThreshold = 16_000
	maxRequestBytes        = 32 * 1024 * 1024
)

type ProxyGateway struct {
	WorkerURL       string
	BypassThreshold int
	workerClient    *http.Client
	anthropicRemote *url.URL
	openaiRemote    *url.URL
}

func main() {
	workerURL := os.Getenv("WORKER_URL")
	if workerURL == "" {
		workerURL = "http://compactor-worker:8000"
	}

	port := os.Getenv("PROXY_PORT")
	if port == "" {
		port = "8642"
	}

	bypassThreshold := defaultBypassThreshold
	if raw := os.Getenv("BYPASS_THRESHOLD_BYTES"); raw != "" {
		parsed, err := strconv.Atoi(raw)
		if err != nil || parsed <= 0 {
			log.Fatalf("invalid BYPASS_THRESHOLD_BYTES: must be a positive integer")
		}
		bypassThreshold = parsed
	}

	anthropicRemote, err := url.Parse(anthropicUpstream)
	if err != nil {
		log.Fatalf("invalid anthropic upstream URL: %v", err)
	}
	openaiRemote, err := url.Parse(openaiUpstream)
	if err != nil {
		log.Fatalf("invalid openai upstream URL: %v", err)
	}

	gateway := &ProxyGateway{
		WorkerURL:       workerURL,
		BypassThreshold: bypassThreshold,
		workerClient:    &http.Client{Timeout: 10 * time.Second},
		anthropicRemote: anthropicRemote,
		openaiRemote:    openaiRemote,
	}

	mux := http.NewServeMux()
	mux.HandleFunc("/v1/messages", gateway.HandleAnthropicProxy)
	mux.HandleFunc("/v1/chat/completions", gateway.HandleOpenAIProxy)

	srv := &http.Server{
		Addr:    ":" + port,
		Handler: mux,
		// ReadTimeout caps inbound request headers + body.
		ReadTimeout: 30 * time.Second,
		// WriteTimeout intentionally omitted — streaming SSE responses must not be cut off.
	}

	slog.Info("PromptDecimator Gateway listening", "port", port)
	if err := srv.ListenAndServe(); err != nil {
		log.Fatalf("Gateway failure: %v", err)
	}
}

func (p *ProxyGateway) shouldBypass(bodyBytes []byte) bool {
	threshold := p.BypassThreshold
	if threshold <= 0 {
		threshold = defaultBypassThreshold
	}
	return len(bodyBytes) <= threshold
}

// compressPayload forwards bodyBytes to the worker at workerPath and returns the compressed
// payload. If the worker is unreachable or returns non-200, it returns bodyBytes unmodified
// (fail-open: compression failure must never block a request).
func (p *ProxyGateway) compressPayload(ctx context.Context, workerPath string, bodyBytes []byte) []byte {
	req, err := http.NewRequestWithContext(ctx, http.MethodPost, p.WorkerURL+workerPath, bytes.NewBuffer(bodyBytes))
	if err != nil {
		slog.Error("failed to build worker request", "error", err)
		return bodyBytes
	}
	req.Header.Set("Content-Type", "application/json")

	resp, err := p.workerClient.Do(req)
	if err != nil {
		slog.Warn("worker unreachable, falling back to raw payload", "error", err)
		return bodyBytes
	}
	defer func() { _ = resp.Body.Close() }()

	if resp.StatusCode != http.StatusOK {
		slog.Warn("worker returned non-200, falling back to raw payload", "status", resp.StatusCode)
		return bodyBytes
	}

	compressed, err := io.ReadAll(resp.Body)
	if err != nil {
		slog.Warn("failed to read worker response, falling back", "error", err)
		return bodyBytes
	}
	if len(compressed) == 0 || !json.Valid(compressed) {
		slog.Warn("worker returned empty or invalid JSON, falling back to raw payload")
		return bodyBytes
	}
	return compressed
}

func (p *ProxyGateway) HandleAnthropicProxy(w http.ResponseWriter, r *http.Request) {
	r.Body = http.MaxBytesReader(w, r.Body, maxRequestBytes)
	bodyBytes, err := io.ReadAll(r.Body)
	if err != nil {
		var maxErr *http.MaxBytesError
		if errors.As(err, &maxErr) {
			http.Error(w, "request too large", http.StatusRequestEntityTooLarge)
		} else {
			http.Error(w, "read error", http.StatusInternalServerError)
		}
		return
	}
	_ = r.Body.Close()

	targetPayload := bodyBytes
	if !p.shouldBypass(bodyBytes) {
		targetPayload = p.compressPayload(r.Context(), "/v1/compress/anthropic", bodyBytes)
	}

	remote := p.anthropicRemote
	proxy := &httputil.ReverseProxy{
		Rewrite: func(req *httputil.ProxyRequest) {
			req.SetURL(remote)
			req.Out.Host = remote.Host
		},
	}

	r.Body = io.NopCloser(bytes.NewBuffer(targetPayload))
	r.ContentLength = int64(len(targetPayload))

	proxy.ServeHTTP(w, r)
}

func (p *ProxyGateway) HandleOpenAIProxy(w http.ResponseWriter, r *http.Request) {
	r.Body = http.MaxBytesReader(w, r.Body, maxRequestBytes)
	bodyBytes, err := io.ReadAll(r.Body)
	if err != nil {
		var maxErr *http.MaxBytesError
		if errors.As(err, &maxErr) {
			http.Error(w, "request too large", http.StatusRequestEntityTooLarge)
		} else {
			http.Error(w, "read error", http.StatusInternalServerError)
		}
		return
	}
	_ = r.Body.Close()

	targetPayload := bodyBytes
	if !p.shouldBypass(bodyBytes) {
		targetPayload = p.compressPayload(r.Context(), "/v1/compress/openai", bodyBytes)
	}

	remote := p.openaiRemote
	proxy := &httputil.ReverseProxy{
		Rewrite: func(req *httputil.ProxyRequest) {
			req.SetURL(remote)
			req.Out.Host = remote.Host
		},
	}

	r.Body = io.NopCloser(bytes.NewBuffer(targetPayload))
	r.ContentLength = int64(len(targetPayload))

	proxy.ServeHTTP(w, r)
}
