//go:build integration

package outlinecaddy

import (
	"encoding/json"
	"net"
	"strings"
	"testing"

	"github.com/caddyserver/caddy/v2"
)

// TestCaddyMixedGOSTCompatibility runs independently compiled clients against
// the same listener/key list. Only target admission is changed to loopback by
// the existing fixture; production cipher selection and SS/WS handlers run.
func TestCaddyMixedGOSTCompatibility(t *testing.T) {
	gostClient := requiredEnv(t, "OUTLINE_COMPAT_GOST_CLIENT")
	releasedClient := requiredEnv(t, "OUTLINE_COMPAT_RELEASED_CLIENT")
	certs := makeIntegrationCertificate(t)
	tcpEcho := startTCPEcho(t)
	udpEcho := startUDPEcho(t)
	for _, version := range []string{"1.2", "1.3"} {
		t.Run("outer_tls_"+version, func(t *testing.T) {
			server := startIntegrationCaddy(t, certs, version, true, true, "mixed-cipher-static")
			probe, err := net.Listen("tcp", "127.0.0.1:0")
			if err != nil {
				t.Fatal(err)
			}
			nativeAddress := probe.Addr().String()
			_ = probe.Close()
			var config map[string]any
			if err := json.Unmarshal(integrationCaddyConfig(certs, server.address, version, true, true, server.staticRoot), &config); err != nil {
				t.Fatal(err)
			}
			apps := config["apps"].(map[string]any)
			keys := []any{}
			for _, method := range []string{"chacha20-ietf-poly1305", "aes-128-gcm", "kuznyechik-mgm"} {
				keys = append(keys, map[string]any{"id": "same-account", "cipher": method, "secret": integrationSecret})
			}
			handlers := apps["outline"].(map[string]any)["connection_handlers"].([]any)
			handlers[0].(map[string]any)["handle"].(map[string]any)["keys"] = keys
			apps["layer4"] = map[string]any{"servers": map[string]any{"native": map[string]any{
				"listen": []string{nativeAddress}, "routes": []any{map[string]any{"handle": []any{
					map[string]any{"handler": "outline", "connection_handler": "compat"},
				}}},
			}}}
			raw, err := json.Marshal(config)
			if err != nil {
				t.Fatal(err)
			}
			if err := caddy.Load(raw, true); err != nil {
				t.Fatalf("load mixed-cipher fixture: %v", err)
			}
			server.client.CloseIdleConnections()
			assertHTTPBody(t, server.client, server.url("/static.txt"), "mixed-cipher-static")
			assertHTTPBody(t, server.client, server.url("/account.txt"), "account-ok")

			for _, method := range []string{"chacha20-ietf-poly1305", "aes-128-gcm", "kuznyechik-mgm"} {
				t.Run(method, func(t *testing.T) {
					streamArgs := []string{"-method", method, "-target", tcpEcho.Addr().String(), "-secret", integrationSecret, "-timeout", "10s"}
					output := runCompatClient(t, gostClient, append(streamArgs, "-mode", "ss", "-ss-address", nativeAddress)...)
					if !strings.Contains(output, "verified stream 65536 bytes") {
						t.Fatal("native SS did not verify its body")
					}
					output = runCompatClient(t, gostClient, append(streamArgs, "-mode", "stream", "-wss-url", server.wssURL("/stream"), "-server-name", tunnelTestHost, "-outer-tls-version", version, "-ca-file", certs.caFile)...)
					if !strings.Contains(output, "verified stream 65536 bytes") {
						t.Fatal("WSS stream did not verify its body")
					}
					output = runCompatClient(t, gostClient, "-method", method, "-mode", "packet", "-wss-url", server.wssURL("/packet"), "-server-name", tunnelTestHost, "-outer-tls-version", version, "-ca-file", certs.caFile, "-target", udpEcho.LocalAddr().String(), "-secret", integrationSecret, "-timeout", "10s")
					for _, size := range []string{"84", "1335", "4092", "4093", "8192", "16384"} {
						if !strings.Contains(output, "verified encrypted packet "+size+" bytes") {
							t.Fatalf("missing mixed-cipher packet size %s", size)
						}
					}
				})
			}
			// The unmodified released client still authenticates on the same
			// listener after a GOST client has used the shared key list.
			runCompatClient(t, releasedClient, "-mode", "packet", "-wss-url", server.wssURL("/packet"), "-server-name", tunnelTestHost, "-outer-tls-version", version, "-ca-file", certs.caFile, "-target", udpEcho.LocalAddr().String(), "-secret", integrationSecret, "-timeout", "10s")
			output, clientErr := runCompatClientResult(t, gostClient, "-method", "kuznyechik-mgm", "-mode", "http3", "-wss-url", server.wssURL("/packet"), "-server-name", tunnelTestHost, "-outer-tls-version", version, "-ca-file", certs.caFile, "-cert-file", certs.certFile, "-key-file", certs.keyFile, "-secret", integrationSecret, "-transfer-bytes", "10000000", "-repetitions", "1", "-timeout", "3m")
			if clientErr != nil {
				if len(output) > 4096 {
					output = output[len(output)-4096:]
				}
				t.Fatalf("GOST HTTP/3 fixture failed: %s", strings.TrimSpace(output))
			}
			if !strings.Contains(output, "verified HTTP/3 transfer 1/1: 10000000 bytes") {
				t.Fatal("GOST HTTP/3 body was not verified")
			}
			t.Logf("GOST HTTP/3 outer TLS %s: %s", version, strings.TrimSpace(output))

			if version == "1.3" {
				t.Run("gost_reject_wrong_tls_identity", func(t *testing.T) {
					before := packetReads.Load()
					if _, err := runCompatClientResult(t, gostClient, "-method", "kuznyechik-mgm", "-mode", "packet", "-wss-url", server.wssURL("/packet"), "-server-name", "wrong.tunnel.test", "-ca-file", certs.caFile, "-target", udpEcho.LocalAddr().String(), "-secret", integrationSecret, "-timeout", "3s"); err == nil {
						t.Fatal("GOST client accepted the wrong TLS hostname")
					}
					if packetReads.Load() != before {
						t.Fatal("failed TLS authentication reached the packet target")
					}
				})
				for _, mode := range []string{"ss", "stream", "packet"} {
					for _, failure := range []string{"wrong-secret", "unconfigured-cipher"} {
						t.Run(mode+"_reject_"+failure, func(t *testing.T) {
							method, secret := "kuznyechik-mgm", integrationSecret
							if failure == "wrong-secret" {
								secret += "-incorrect"
							} else {
								method = "aes-256-gcm"
							}
							target := tcpEcho.Addr().String()
							if mode == "packet" {
								target = udpEcho.LocalAddr().String()
							}
							args := []string{"-method", method, "-secret", secret, "-mode", mode, "-target", target, "-timeout", "2s"}
							if mode == "ss" {
								args = append(args, "-ss-address", nativeAddress)
							} else {
								path := "/stream"
								if mode == "packet" {
									path = "/packet"
								}
								args = append(args, "-wss-url", server.wssURL(path), "-server-name", tunnelTestHost, "-ca-file", certs.caFile)
							}
							beforeStreams, beforePackets := streamDials.Load(), packetReads.Load()
							if _, err := runCompatClientResult(t, gostClient, args...); err == nil {
								t.Fatal("invalid credentials authenticated")
							}
							if streamDials.Load() != beforeStreams || packetReads.Load() != beforePackets {
								t.Fatal("rejected credentials reached a target")
							}
						})
					}
				}
			}
		})
	}
}
