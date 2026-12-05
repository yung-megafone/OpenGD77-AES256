#!/bin/sh
# Build and run every host test in tests/. Run from MDUV380_firmware/. Exit status = number of
# failing tests. Each test's build line is the one in its own header; this just centralises them.
cd "$(dirname "$0")/.." || exit 1
OUT=${TMPDIR:-/tmp}/opengd77-tests
mkdir -p "$OUT"
CRYPTO="application/source/crypto/dmr_aes.c application/source/crypto/dmr_ep.c application/source/crypto/tyt_bp.c application/source/crypto/dmr_tyt_ep.c"
CMAC="application/source/crypto/dmr_cmac.c"
HOOK="-DKS_FLASH_BASE=0xF0000 application/source/crypto/dmr_aes_hook.c application/source/crypto/keystore.c tests/stubs/keystore_port_flash.c"
fails=0
run() {
    name=$1; shift
    if gcc -O2 -Wall -o "$OUT/$name" "$@" && "$OUT/$name" > "$OUT/$name.log" 2>&1; then
        echo "PASS $name: $(tail -1 "$OUT/$name.log")"
    else
        echo "FAIL $name (see $OUT/$name.log)"; tail -20 "$OUT/$name.log"; fails=$((fails + 1))
    fi
}
run test_dmr_aes      -Iapplication/include -Iapplication/include/crypto tests/test_dmr_aes.c $CRYPTO
run test_dmr_ep       -Iapplication/include -Iapplication/include/crypto tests/test_dmr_ep.c $CRYPTO
run test_emb_sb       -Iapplication/include -Iapplication/include/crypto tests/test_emb_sb.c $CRYPTO
run test_le_mi        -Iapplication/include -Iapplication/include/crypto tests/test_le_mi.c $CRYPTO
run test_key_check    -Itests/stubs -Iapplication/include tests/test_key_check.c $HOOK $CRYPTO
run test_tyt_ep       -Itests/stubs -Iapplication/include tests/test_tyt_ep.c $HOOK $CRYPTO
run test_ep_rx        -Itests/stubs -Iapplication/include tests/test_ep_rx.c $HOOK $CRYPTO
run test_ep_tx        -Itests/stubs -Iapplication/include tests/test_ep_tx.c $HOOK $CRYPTO
run test_rx_bootstrap -Itests/stubs -Iapplication/include tests/test_rx_bootstrap.c $HOOK $CRYPTO
run test_rx_bootstrap_diag -DDMR_AES_DIAG_RX -Itests/stubs -Iapplication/include tests/test_rx_bootstrap.c $HOOK $CRYPTO
run test_rx_stale_pi  -Itests/stubs -Iapplication/include tests/test_rx_stale_pi.c $HOOK $CRYPTO
run test_tx_state     -Itests/stubs -Iapplication/include tests/test_tx_state.c $HOOK $CRYPTO
run test_keystore    -Iapplication/include tests/test_keystore.c application/source/crypto/keystore.c $CRYPTO
run test_ks_import   -Itests/stubs -Iapplication/include tests/test_ks_import.c $HOOK $CRYPTO
run test_ks_cps      -Itests/stubs -Iapplication/include tests/test_ks_cps.c application/source/crypto/ks_cps.c $HOOK $CRYPTO
run test_tyt_bp      -Itests/stubs -Iapplication/include tests/test_tyt_bp.c $HOOK $CRYPTO
run test_sms_rx       -DENABLE_DMR_DATA -Itests/stubs -Iapplication/include tests/test_sms_rx.c application/source/functions/dmr_sms.c $HOOK $CRYPTO
run test_scanreject   -DENABLE_FAST_SCAN -Iapplication/include tests/test_scanreject.c application/source/functions/scanreject.c
run test_prov_crypto  -DENABLE_REMOTE_PROVISION -Iapplication/include -Iapplication/include/crypto tests/test_prov_crypto.c $CMAC $CRYPTO
run test_prov_rx      -DENABLE_DMR_DATA -DENABLE_REMOTE_PROVISION -Itests/stubs -Iapplication/include tests/test_prov_rx.c application/source/functions/dmr_prov.c application/source/functions/dmr_sms.c $HOOK $CRYPTO $CMAC
run test_sms_rx_prov  -DENABLE_DMR_DATA -DENABLE_REMOTE_PROVISION -Itests/stubs -Iapplication/include tests/test_sms_rx.c tests/stubs/prov_stubs.c application/source/functions/dmr_sms.c application/source/functions/dmr_prov.c $HOOK $CRYPTO $CMAC
echo "$fails failing test program(s)"
exit $fails
