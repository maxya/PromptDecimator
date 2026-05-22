package main

import (
	"bytes"
	"io"
	"log"
	"log/slog"
	"net/http"
	"net/http/httputil"
	"net/url"
	"os"
	"time"
)

type ProxyGateway struct {
	WorkerURL    string
	workerClient *http.Client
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

	gateway := &ProxyGateway{
		WorkerURL:    workerURL,
		workerClient: &http.Client{Timeout: 10 * time.Second},
	}

	http.HandleFunc("/v1/messages", gateway.HandleAnthropicProxy)
	http.HandleFunc("/v1/chat/completions", gateway.HandleOpenAIProxy)

	slog.Info("PromptDecimator Gateway listening", "port", port)
	if err := http.ListenAndServe(":"+port, nil); err != nil {
		log.Fatalf("Gateway failure: %v", err)
	}
}

func (p *ProxyGateway) HandleAnthropicProxy(w http.ResponseWriter, r *http.Request) {
	bodyBytes, err := io.ReadAll(r.Body)
	if err != nil {
		http.Error(w, "Read error", http.StatusInternalServerError)
		return
	}
	r.Body.Close()

	var targetPayload []byte
	if len(bodyBytes) > 16000 {
		req, _ := http.NewRequestWithContext(r.Context(), http.MethodPost, p.WorkerURL+"/v1/compress/anthropic", bytes.NewBuffer(bodyBytes))
		req.Header.Set("Content-Type", "application/json")
		resp, err := p.workerClient.Do(req)
		if err != nil {
			slog.Warn("worker unreachable, falling back to raw payload", "error", err)
			targetPayload = bodyBytes
		} else {
			defer resp.Body.Close()
			if resp.StatusCode != http.StatusOK {
				slog.Warn("worker returned non-200, falling back to raw payload", "status", resp.StatusCode)
				targetPayload = bodyBytes
			} else {
				targetPayload, _ = io.ReadAll(resp.Body)
			}
		}
	} else {
		targetPayload = bodyBytes
	}

	remote, _ := url.Parse("https://api.anthropic.com")
	proxy := httputil.NewSingleHostReverseProxy(remote)
	proxy.Director = func(req *http.Request) {
		req.URL.Scheme = remote.Scheme
		req.URL.Host = remote.Host
		req.Host = remote.Host
	}

	r.Body = io.NopCloser(bytes.NewBuffer(targetPayload))
	r.ContentLength = int64(len(targetPayload))

	proxy.ServeHTTP(w, r)
}

func (p *ProxyGateway) HandleOpenAIProxy(w http.ResponseWriter, r *http.Request) {
	bodyBytes, err := io.ReadAll(r.Body)
	if err != nil {
		http.Error(w, "Read error", http.StatusInternalServerError)
		return
	}
	r.Body.Close()

	var targetPayload []byte
	if len(bodyBytes) > 16000 {
		req, _ := http.NewRequestWithContext(r.Context(), http.MethodPost, p.WorkerURL+"/v1/compress/openai", bytes.NewBuffer(bodyBytes))
		req.Header.Set("Content-Type", "application/json")
		resp, err := p.workerClient.Do(req)
		if err != nil {
			slog.Warn("worker unreachable, falling back to raw payload", "error", err)
			targetPayload = bodyBytes
		} else {
			defer resp.Body.Close()
			if resp.StatusCode != http.StatusOK {
				slog.Warn("worker returned non-200, falling back to raw payload", "status", resp.StatusCode)
				targetPayload = bodyBytes
			} else {
				targetPayload, _ = io.ReadAll(resp.Body)
			}
		}
	} else {
		targetPayload = bodyBytes
	}

	remote, _ := url.Parse("https://api.openai.com")
	proxy := httputil.NewSingleHostReverseProxy(remote)
	proxy.Director = func(req *http.Request) {
		req.URL.Scheme = remote.Scheme
		req.URL.Host = remote.Host
		req.Host = remote.Host
	}

	r.Body = io.NopCloser(bytes.NewBuffer(targetPayload))
	r.ContentLength = int64(len(targetPayload))

	proxy.ServeHTTP(w, r)
}
