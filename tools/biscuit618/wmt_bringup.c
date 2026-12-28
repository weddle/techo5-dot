// SPDX-License-Identifier: MIT
/*
 * Clean-room MediaTek MT8163 CONSYS WMT bring-up daemon (C99, word-size agnostic)
 *
 * Replaces Android's proprietary Bionic binaries:
 *   - /system/vendor/bin/wmt_loader   (/dev/wmtdetect chip detect & module init)
 *   - /system/vendor/bin/wmt_launcher (/dev/stpwmt HIF config, patch discovery,
 *                                      and kernel->userspace command responder)
 *
 * Designed for mainline-ported Linux 6.1 / Alpine (musl or glibc, ILP32/LP64)
 * using LibreEcho-mt8163-connectivity (compat/wmt_detect_abi.c + conn_soc/).
 *
 * Build example:
 *   cc -std=c99 -Wall -Wextra -Werror -O2 wmt_bringup.c -o wmt_bringup
 */

#define _DEFAULT_SOURCE
#define _POSIX_C_SOURCE 200809L

#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <poll.h>
#include <signal.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <strings.h>
#include <sys/ioctl.h>
#include <sys/stat.h>
#include <sys/types.h>
#include <sys/wait.h>
#include <termios.h>
#include <time.h>
#include <unistd.h>

/* -------------------------------------------------------------------------
 * Kernel ABI definitions (compat/wmt_detect_abi.c & conn_soc/wmt_dev.c)
 * ------------------------------------------------------------------------- */

#define WMT_DETECT_DEV          "/dev/wmtdetect"
#define WMT_STP_DEV             "/dev/stpwmt"
#define DEFAULT_FW_DIR          "/lib/firmware"
#define FALLBACK_FW_DIR         "/vendor/firmware"
#define DEFAULT_UART_DEV        "/dev/ttyMT2"
#define DEFAULT_WMT_CFG_NAME    "WMT_SOC.cfg"

/* /dev/wmtdetect ('w' = 0x77) ioctls */
#define WMT_DETECT_IOC_MAGIC    'w'
#define COMBO_IOCTL_GET_CHIP_ID      _IOR(WMT_DETECT_IOC_MAGIC, 0, int)
#define COMBO_IOCTL_SET_CHIP_ID      _IOW(WMT_DETECT_IOC_MAGIC, 1, int)
#define COMBO_IOCTL_EXT_CHIP_DETECT  _IOR(WMT_DETECT_IOC_MAGIC, 2, int)
#define COMBO_IOCTL_GET_SOC_CHIP_ID  _IOR(WMT_DETECT_IOC_MAGIC, 3, int)
#define COMBO_IOCTL_DO_MODULE_INIT   _IOR(WMT_DETECT_IOC_MAGIC, 4, int)
#define COMBO_IOCTL_MODULE_CLEANUP   _IOR(WMT_DETECT_IOC_MAGIC, 5, int)
#define COMBO_IOCTL_EXT_CHIP_PWR_ON  _IOR(WMT_DETECT_IOC_MAGIC, 6, int)
#define COMBO_IOCTL_EXT_CHIP_PWR_OFF _IOR(WMT_DETECT_IOC_MAGIC, 7, int)
#define COMBO_IOCTL_DO_SDIO_AUTOK    _IOR(WMT_DETECT_IOC_MAGIC, 8, int)

/* /dev/stpwmt (0xa0) ioctls */
#define WMT_IOC_MAGIC           0xa0
#define WMT_IOCTL_SET_PATCH_NAME    _IOW(WMT_IOC_MAGIC,  4, char *)
#define WMT_IOCTL_SET_STP_MODE      _IOW(WMT_IOC_MAGIC,  5, int)
#define WMT_IOCTL_FUNC_ONOFF_CTRL   _IOW(WMT_IOC_MAGIC,  6, int)
#define WMT_IOCTL_LPBK_POWER_CTRL   _IOW(WMT_IOC_MAGIC,  7, int)
#define WMT_IOCTL_GET_CHIP_INFO     _IOR(WMT_IOC_MAGIC, 12, int)
#define WMT_IOCTL_SET_LAUNCHER_KILL _IOW(WMT_IOC_MAGIC, 13, int)
#define WMT_IOCTL_SET_PATCH_NUM     _IOW(WMT_IOC_MAGIC, 14, int)
#define WMT_IOCTL_SET_PATCH_INFO    _IOW(WMT_IOC_MAGIC, 15, char *)
#define WMT_IOCTL_PORT_NAME         _IOWR(WMT_IOC_MAGIC, 20, char *)
#define WMT_IOCTL_WMT_CFG_NAME      _IOWR(WMT_IOC_MAGIC, 21, char *)
#define WMT_IOCTL_WMT_QUERY_CHIPID  _IOR(WMT_IOC_MAGIC, 22, int)
#define WMT_IOCTL_WMT_TELL_CHIPID   _IOW(WMT_IOC_MAGIC, 23, int)
#define WMT_IOCTL_WMT_COREDUMP_CTRL _IOW(WMT_IOC_MAGIC, 24, int)

/* STP UART line discipline and HCI/UART setup ioctl */
#ifndef N_MTKSTP
#define N_MTKSTP 16
#endif
#ifndef HCIUARTSETPROTO
#define HCIUARTSETPROTO _IOW('U', 200, int)
#endif
#define MTK_STP_UART_SET_FLAG _IOW('U', 200, int)

/* STP / HIF modes (packed into bits [3:0] of WMT_IOCTL_SET_STP_MODE arg) */
enum wmt_stp_mode {
    STP_MODE_DISABLE   = 0,
    STP_MODE_UART_FULL = 1,
    STP_MODE_SDIO      = 2,
    STP_MODE_BTIF_FULL = 3, /* Built-in MT8163 CONSYS BTIF default */
    STP_MODE_UART_MAND = 4
};

/* FM transport strap (packed into bits [7:4] of WMT_IOCTL_SET_STP_MODE arg) */
enum wmt_fm_mode {
    WMT_FM_NONE = 0,
    WMT_FM_I2C  = 1,
    WMT_FM_COMM = 2
};

/* WMT_IOCTL_GET_CHIP_INFO selector values */
enum wmt_chip_info_sel {
    WMT_CHIN_CHIPID = 0,
    WMT_CHIN_HWVER  = 1,
    WMT_CHIN_FWVER  = 2
};

/* Word-size agnostic kernel ABI struct passed via WMT_IOCTL_SET_PATCH_INFO */
typedef struct {
    uint32_t dowloadSeq;
    uint8_t  addRess[4];
    uint8_t  patchName[256];
} wmt_patch_info_t;

/* Compile-time layout invariants across 32-bit and 64-bit targets */
typedef char assert_wmt_patch_info_size[(sizeof(wmt_patch_info_t) == 264U) ? 1 : -1];

/* 28-byte header at start of ROMv2_lm_patch_*_hdr.bin */
#define WMT_PATCH_HDR_LEN 28U
#define WMT_CHIP_ID_MT8163 0x8163U
#define MTK_OPEN_RETRY_MAX 60
#define MTK_PWRON_RETRY_MAX 20

/* -------------------------------------------------------------------------
 * Global daemon state & signal handling
 * ------------------------------------------------------------------------- */

static volatile sig_atomic_t g_stop_requested = 0;
static int g_stpwmt_fd = -1;
static int g_uart_fd = -1;

struct wmt_config {
    uint32_t chip_id;
    uint32_t stp_mode;
    uint32_t fm_mode;
    uint32_t uart_baud;
    int      coredump_ctrl;
    int      skip_detect;
    int      power_on_probe;
    char     fw_dir[256];
    char     uart_dev[128];
    char     wmt_cfg_name[128];
};

static void sleep_ms(uint32_t ms)
{
    struct timespec ts;
    ts.tv_sec = (time_t)(ms / 1000U);
    ts.tv_nsec = (long)(ms % 1000U) * 1000000L;
    while (nanosleep(&ts, &ts) == -1 && errno == EINTR) {
        if (g_stop_requested) {
            break;
        }
    }
}

static void on_termination_signal(int sig)
{
    (void)sig;
    g_stop_requested = 1;
}

static int install_signal_handlers(void)
{
    struct sigaction sa;
    memset(&sa, 0, sizeof(sa));
    sa.sa_handler = on_termination_signal;
    sigemptyset(&sa.sa_mask);
    if (sigaction(SIGTERM, &sa, NULL) != 0) {
        return -1;
    }
    if (sigaction(SIGINT, &sa, NULL) != 0) {
        return -1;
    }
    return 0;
}

static int is_supported_chip_id(uint32_t chip_id)
{
    static const uint32_t known_ids[] = {
        0x6620U, 0x6628U, 0x6630U, 0x6632U,
        0x6572U, 0x6582U, 0x6592U, 0x6571U,
        0x8127U, 0x6752U, 0x0321U, 0x0335U,
        0x0337U, 0x6735U, 0x6580U, 0x0326U,
        0x6755U, 0x6570U, 0x8163U, 0x6797U,
        0x0279U, 0x0551U, 0x6757U
    };
    size_t i;
    for (i = 0; i < sizeof(known_ids) / sizeof(known_ids[0]); ++i) {
        if (known_ids[i] == chip_id) {
            return 1;
        }
    }
    return 0;
}

static uint32_t normalize_module_chip_id(uint32_t chip_id)
{
    switch (chip_id) {
    case 0x0321U:
    case 0x0335U:
    case 0x0337U:
        return 0x6735U;
    case 0x0326U:
        return 0x6755U;
    case 0x0551U:
        return 0x6757U;
    case 0x0279U:
        return 0x6797U;
    default:
        return chip_id;
    }
}

static const char *patch_prefix_for_chip(uint32_t chip_id)
{
    switch (chip_id) {
    case 0x6620U:
        return "mt6620_patch";
    case 0x6628U:
        return "mt6628_patch";
    case 0x6630U:
        return "mt6630_patch";
    case 0x6632U:
        return "mt6632_patch";
    case 0x8163U:
    case 0x6580U:
    case 0x6735U:
    case 0x6752U:
    case 0x6755U:
    case 0x6757U:
    case 0x6570U:
    case 0x8127U:
        return "ROMv2_lm_patch";
    case 0x6797U:
        return "ROMv3_lm_patch";
    default:
        return "ROMv2_lm_patch";
    }
}

static int open_dev_with_retry(const char *path, int flags, uint32_t max_tries, uint32_t delay_ms)
{
    uint32_t attempt;
    for (attempt = 0; attempt < max_tries && !g_stop_requested; ++attempt) {
        int fd = open(path, flags);
        if (fd >= 0) {
            return fd;
        }
        if (attempt == 0) {
            fprintf(stderr, "wmt_bringup: waiting for %s (%s)\n", path, strerror(errno));
        }
        sleep_ms(delay_ms);
    }
    return -1;
}

/* -------------------------------------------------------------------------
 * Phase 1: wmt_loader replacement (/dev/wmtdetect)
 * ------------------------------------------------------------------------- */

static int run_wmt_detect_loader(struct wmt_config *cfg)
{
    int fd;
    int ret;
    int ext_detected = 0;
    uint32_t detected_id = cfg->chip_id;
    uint32_t mod_id;

    fd = open_dev_with_retry(WMT_DETECT_DEV, O_RDWR | O_NOCTTY, 20U, 300U);
    if (fd < 0) {
        fprintf(stderr, "wmt_bringup: cannot open %s (%s)\n", WMT_DETECT_DEV, strerror(errno));
        return -1;
    }

    if (detected_id == 0U) {
        if (ioctl(fd, COMBO_IOCTL_EXT_CHIP_PWR_ON, 0) == 0 &&
            ioctl(fd, COMBO_IOCTL_EXT_CHIP_DETECT, 0) == 0) {
            ret = ioctl(fd, COMBO_IOCTL_GET_CHIP_ID, 0);
            if (ret > 0) {
                detected_id = (uint32_t)ret;
                ext_detected = 1;
            }
        }
        if (!ext_detected) {
            ret = ioctl(fd, COMBO_IOCTL_GET_SOC_CHIP_ID, 0);
            if (ret <= 0) {
                fprintf(stderr, "wmt_bringup: failed to query SoC chip ID (%s)\n", strerror(errno));
                close(fd);
                return -1;
            }
            detected_id = (uint32_t)ret;
        }
        if (ext_detected) {
            (void)ioctl(fd, COMBO_IOCTL_DO_SDIO_AUTOK, (unsigned long)detected_id);
            (void)ioctl(fd, COMBO_IOCTL_EXT_CHIP_PWR_OFF, 0);
        }
    }

    if (!is_supported_chip_id(detected_id)) {
        fprintf(stderr, "wmt_bringup: unsupported chip ID 0x%04x\n", (unsigned int)detected_id);
        close(fd);
        return -1;
    }

    cfg->chip_id = detected_id;
    (void)ioctl(fd, COMBO_IOCTL_SET_CHIP_ID, (unsigned long)detected_id);

    mod_id = normalize_module_chip_id(detected_id);
    if (ioctl(fd, COMBO_IOCTL_MODULE_CLEANUP, (unsigned long)mod_id) != 0) {
        fprintf(stderr, "wmt_bringup: MODULE_CLEANUP(0x%04x) failed: %s\n",
                (unsigned int)mod_id, strerror(errno));
        close(fd);
        return -1;
    }
    if (ioctl(fd, COMBO_IOCTL_DO_MODULE_INIT, (unsigned long)mod_id) != 0) {
        fprintf(stderr, "wmt_bringup: DO_MODULE_INIT(0x%04x) failed: %s\n",
                (unsigned int)mod_id, strerror(errno));
        close(fd);
        return -1;
    }

    close(fd);
    fprintf(stderr, "wmt_bringup: loader init done (chip_id=0x%04x)\n", (unsigned int)cfg->chip_id);
    return 0;
}

/* -------------------------------------------------------------------------
 * Optional UART / STP line discipline helpers (for -m uart mode)
 * ------------------------------------------------------------------------- */

static speed_t baud_to_termios_speed(uint32_t baud)
{
    switch (baud) {
    case 115200U:  return B115200;
    case 921600U:  return B921600;
    case 2000000U: return B2000000;
    case 2500000U: return B2500000;
    case 3000000U: return B3000000;
    case 3500000U: return B3500000;
    case 4000000U: return B4000000;
    default:       return B115200;
    }
}

static int setup_uart_baud(int uart_fd, uint32_t baud)
{
    struct termios tio;
    speed_t spd = baud_to_termios_speed(baud);

    if (uart_fd < 0) {
        return -1;
    }
    if (tcgetattr(uart_fd, &tio) != 0) {
        return -1;
    }
    /* Raw mode without relying on non-POSIX cfmakeraw */
    tio.c_iflag &= ~(tcflag_t)(IGNBRK | BRKINT | PARMRK | ISTRIP | INLCR | IGNCR | ICRNL | IXON);
    tio.c_oflag &= ~(tcflag_t)OPOST;
    tio.c_lflag &= ~(tcflag_t)(ECHO | ECHONL | ICANON | ISIG | IEXTEN);
    tio.c_cflag &= ~(tcflag_t)(CSIZE | PARENB);
    tio.c_cflag |= (tcflag_t)(CS8 | CLOCAL | CREAD);
#ifdef CRTSCTS
    tio.c_cflag |= (tcflag_t)CRTSCTS;
#endif
    tio.c_cc[VMIN] = 1;
    tio.c_cc[VTIME] = 0;

    if (cfsetispeed(&tio, spd) != 0 || cfsetospeed(&tio, spd) != 0) {
        return -1;
    }
    tcflush(uart_fd, TCIOFLUSH);
    if (tcsetattr(uart_fd, TCSANOW, &tio) != 0) {
        return -1;
    }
    return 0;
}

static int cmd_open_stp(const struct wmt_config *cfg)
{
    int ldisc = N_MTKSTP;

    if (cfg->stp_mode != STP_MODE_UART_FULL && cfg->stp_mode != STP_MODE_UART_MAND) {
        return 0; /* BTIF/SDIO need no userspace tty line discipline */
    }
    if (g_uart_fd >= 0) {
        return 0;
    }
    g_uart_fd = open(cfg->uart_dev, O_RDWR | O_NOCTTY);
    if (g_uart_fd < 0) {
        fprintf(stderr, "wmt_bringup: open(%s) failed: %s\n", cfg->uart_dev, strerror(errno));
        return -2;
    }
    if (setup_uart_baud(g_uart_fd, 115200U) != 0) {
        close(g_uart_fd);
        g_uart_fd = -1;
        return -3;
    }
    if (ioctl(g_uart_fd, TIOCSETD, &ldisc) != 0) {
        fprintf(stderr, "wmt_bringup: TIOCSETD(N_MTKSTP) failed: %s\n", strerror(errno));
        close(g_uart_fd);
        g_uart_fd = -1;
        return -3;
    }
    (void)ioctl(g_uart_fd, MTK_STP_UART_SET_FLAG, 0);
    return 0;
}

static int cmd_close_stp(const struct wmt_config *cfg)
{
    int ldisc = N_TTY;
    if (cfg->stp_mode != STP_MODE_UART_FULL && cfg->stp_mode != STP_MODE_UART_MAND) {
        return 0;
    }
    if (g_uart_fd >= 0) {
        (void)ioctl(g_uart_fd, TIOCSETD, &ldisc);
        close(g_uart_fd);
        g_uart_fd = -1;
    }
    return 0;
}

/* -------------------------------------------------------------------------
 * Firmware patch scanner & ioctl upload (srh_patch command handler)
 * ------------------------------------------------------------------------- */

struct patch_candidate {
    uint32_t seq;
    uint32_t total_num;
    uint8_t  addr[4];
    char     full_path[256];
};

static int compare_patch_seq(const void *a, const void *b)
{
    const struct patch_candidate *pa = (const struct patch_candidate *)a;
    const struct patch_candidate *pb = (const struct patch_candidate *)b;
    if (pa->seq < pb->seq) {
        return -1;
    }
    if (pa->seq > pb->seq) {
        return 1;
    }
    return 0;
}

static int cmd_srh_patch(const struct wmt_config *cfg)
{
    int chip_ret;
    int fw_ret;
    uint32_t chip_id;
    uint8_t target_fw_lo;
    const char *prefix;
    size_t prefix_len;
    DIR *dir;
    struct dirent *ent;
    struct patch_candidate list[16];
    size_t count = 0;
    uint32_t expected_num = 0;
    size_t i;

    chip_ret = ioctl(g_stpwmt_fd, WMT_IOCTL_GET_CHIP_INFO, (unsigned long)WMT_CHIN_CHIPID);
    chip_id = (chip_ret > 0) ? (uint32_t)chip_ret : cfg->chip_id;
    if (chip_id == 0U) {
        chip_id = WMT_CHIP_ID_MT8163;
    }

    fw_ret = ioctl(g_stpwmt_fd, WMT_IOCTL_GET_CHIP_INFO, (unsigned long)WMT_CHIN_FWVER);
    if (fw_ret < 0) {
        fprintf(stderr, "wmt_bringup: WMT_IOCTL_GET_CHIP_INFO(FWVER) failed: %s\n", strerror(errno));
        return -1;
    }
    target_fw_lo = (uint8_t)((uint32_t)fw_ret & 0xFFU);

    prefix = patch_prefix_for_chip(chip_id);
    prefix_len = strlen(prefix);

    dir = opendir(cfg->fw_dir);
    if (dir == NULL) {
        fprintf(stderr, "wmt_bringup: opendir(%s) failed: %s\n", cfg->fw_dir, strerror(errno));
        return -2;
    }

    while ((ent = readdir(dir)) != NULL) {
        uint8_t hdr[WMT_PATCH_HDR_LEN];
        char full[256];
        int n;
        int pfd;
        ssize_t rlen;
        uint8_t b0;
        uint32_t total_num;
        uint32_t seq;

        if (strncmp(ent->d_name, prefix, prefix_len) != 0) {
            continue;
        }
        n = snprintf(full, sizeof(full), "%s/%s", cfg->fw_dir, ent->d_name);
        if (n < 0 || (size_t)n >= sizeof(full)) {
            continue;
        }

        pfd = open(full, O_RDONLY);
        if (pfd < 0) {
            continue;
        }
        rlen = read(pfd, hdr, sizeof(hdr));
        close(pfd);
        if (rlen != (ssize_t)sizeof(hdr)) {
            continue;
        }

        /*
         * Patch header offsets:
         *   0x00..0x0F: ASCII build date
         *   0x10..0x13: ASCII platform ("1636")
         *   0x14..0x15: u2HwVer
         *   0x16..0x17: u2SwVer (offset 0x16 holds low version byte 0x8a)
         *   0x18..0x1B: patch_info[0..3]
         */
        if (hdr[0x16] != target_fw_lo && hdr[0x17] != target_fw_lo) {
            continue;
        }

        b0 = hdr[0x18];
        total_num = (uint32_t)(b0 >> 4);
        seq = (uint32_t)(b0 & 0x0FU);
        if (total_num == 0U || seq == 0U || seq > total_num) {
            continue;
        }
        if (count >= sizeof(list) / sizeof(list[0])) {
            break;
        }

        list[count].seq = seq;
        list[count].total_num = total_num;
        list[count].addr[0] = 0x00U;
        list[count].addr[1] = hdr[0x19];
        list[count].addr[2] = hdr[0x1A];
        list[count].addr[3] = hdr[0x1B];
        snprintf(list[count].full_path, sizeof(list[count].full_path), "%s", full);
        if (expected_num == 0U) {
            expected_num = total_num;
        }
        count++;
    }
    closedir(dir);

    if (count == 0U || expected_num == 0U) {
        fprintf(stderr, "wmt_bringup: no %s patch matching fw_ver=0x%02x in %s\n",
                prefix, (unsigned int)target_fw_lo, cfg->fw_dir);
        return -3;
    }

    qsort(list, count, sizeof(list[0]), compare_patch_seq);

    if (ioctl(g_stpwmt_fd, WMT_IOCTL_SET_PATCH_NUM, (unsigned long)expected_num) != 0) {
        fprintf(stderr, "wmt_bringup: SET_PATCH_NUM(%u) failed: %s\n",
                (unsigned int)expected_num, strerror(errno));
        return -4;
    }

    for (i = 0; i < count; ++i) {
        wmt_patch_info_t info;
        memset(&info, 0, sizeof(info));
        info.dowloadSeq = list[i].seq;
        memcpy(info.addRess, list[i].addr, sizeof(info.addRess));
        snprintf((char *)info.patchName, sizeof(info.patchName), "%s", list[i].full_path);

        if (ioctl(g_stpwmt_fd, WMT_IOCTL_SET_PATCH_INFO, &info) != 0) {
            fprintf(stderr, "wmt_bringup: SET_PATCH_INFO(seq=%u, %s) failed: %s\n",
                    (unsigned int)info.dowloadSeq, list[i].full_path, strerror(errno));
            return -5;
        }
        fprintf(stderr, "wmt_bringup: registered patch seq=%u/%u addr=0x%02x%02x%02x%02x %s\n",
                (unsigned int)info.dowloadSeq, (unsigned int)expected_num,
                info.addRess[0], info.addRess[1], info.addRess[2], info.addRess[3],
                list[i].full_path);
    }
    return 0;
}

static int dispatch_stpwmt_cmd(const struct wmt_config *cfg, const char *cmd)
{
    if (strcmp(cmd, "srh_patch") == 0) {
        return cmd_srh_patch(cfg);
    }
    if (strcmp(cmd, "open_stp") == 0) {
        return cmd_open_stp(cfg);
    }
    if (strcmp(cmd, "close_stp") == 0) {
        return cmd_close_stp(cfg);
    }
    if (strcmp(cmd, "rst_stp") == 0) {
        int rc = cmd_close_stp(cfg);
        return (rc == 0) ? cmd_open_stp(cfg) : rc;
    }
    if (strncmp(cmd, "baud_", 5) == 0) {
        uint32_t baud = (uint32_t)strtoul(cmd + 5, NULL, 10);
        if (cfg->stp_mode != STP_MODE_UART_FULL && cfg->stp_mode != STP_MODE_UART_MAND) {
            return 0;
        }
        return setup_uart_baud(g_uart_fd, baud);
    }
    return 1; /* unrecognized command */
}

static pid_t spawn_pwr_on_worker(int stpwmt_fd)
{
    pid_t pid = fork();
    if (pid == 0) {
        uint32_t i;
        for (i = 0; i < MTK_PWRON_RETRY_MAX; ++i) {
            if (ioctl(stpwmt_fd, WMT_IOCTL_LPBK_POWER_CTRL, 1UL) == 0) {
                fprintf(stderr, "wmt_bringup: initial CONSYS power-on probe succeeded\n");
                _exit(0);
            }
            (void)ioctl(stpwmt_fd, WMT_IOCTL_LPBK_POWER_CTRL, 0UL);
            sleep_ms(1000U);
        }
        fprintf(stderr, "wmt_bringup: initial CONSYS power-on probe timed out\n");
        _exit(1);
    }
    return pid;
}

static int write_ready_marker(const char *ready_path)
{
    char tmp_path[256];
    static const char payload[] = "ok\n";
    int n;
    int fd;
    ssize_t wr;

    if (ready_path == NULL || ready_path[0] == '\0') {
        return -1;
    }
    n = snprintf(tmp_path, sizeof(tmp_path), "%s.tmp", ready_path);
    if (n < 0 || (size_t)n >= sizeof(tmp_path)) {
        return -1;
    }
    fd = open(tmp_path, O_WRONLY | O_CREAT | O_TRUNC, 0644);
    if (fd < 0) {
        fprintf(stderr, "wmt_bringup: open(%s) failed: %s\n", tmp_path, strerror(errno));
        return -1;
    }
    wr = write(fd, payload, sizeof(payload) - 1U);
    if (wr != (ssize_t)(sizeof(payload) - 1U)) {
        fprintf(stderr, "wmt_bringup: write(%s) failed: %s\n", tmp_path, strerror(errno));
        close(fd);
        (void)unlink(tmp_path);
        return -1;
    }
    if (close(fd) != 0) {
        (void)unlink(tmp_path);
        return -1;
    }
    if (rename(tmp_path, ready_path) != 0) {
        fprintf(stderr, "wmt_bringup: rename(%s -> %s) failed: %s\n",
                tmp_path, ready_path, strerror(errno));
        (void)unlink(tmp_path);
        return -1;
    }
    return 0;
}

static void pick_default_fw_dir(struct wmt_config *cfg)
{
    struct stat st;
    if (stat(DEFAULT_FW_DIR, &st) == 0 && S_ISDIR(st.st_mode)) {
        snprintf(cfg->fw_dir, sizeof(cfg->fw_dir), "%s", DEFAULT_FW_DIR);
    } else {
        snprintf(cfg->fw_dir, sizeof(cfg->fw_dir), "%s", FALLBACK_FW_DIR);
    }
}

static void print_usage(const char *argv0)
{
    fprintf(stderr,
            "Usage: %s [options]\n"
            "  -p <fw_dir>    Firmware patch directory (default: /lib/firmware or /vendor/firmware)\n"
            "  -m <mode>      STP HIF mode: btif | sdio | uart (default: btif)\n"
            "  -d <uart_dev>  UART device when -m uart (default: /dev/ttyMT2)\n"
            "  -b <baud>      UART baud rate when -m uart (default: 4000000)\n"
            "  -c <chip_id>   Override SoC chip ID in hex (default: auto/0x8163)\n"
            "  -S             Skip /dev/wmtdetect loader step\n"
            "  -P             Skip initial LPBK_POWER_CTRL power-on probe\n"
            "  -h             Show this help message\n",
            argv0);
}

int main(int argc, char **argv)
{
    struct wmt_config cfg;
    int opt;
    int ret;
    uint32_t hif_arg;
    pid_t pwr_pid = -1;

    memset(&cfg, 0, sizeof(cfg));
    cfg.stp_mode = STP_MODE_BTIF_FULL;
    cfg.fm_mode = WMT_FM_COMM;
    cfg.uart_baud = 4000000U;
    cfg.coredump_ctrl = 0;
    cfg.skip_detect = 0;
    cfg.power_on_probe = 1;
    pick_default_fw_dir(&cfg);
    snprintf(cfg.uart_dev, sizeof(cfg.uart_dev), "%s", DEFAULT_UART_DEV);
    snprintf(cfg.wmt_cfg_name, sizeof(cfg.wmt_cfg_name), "%s", DEFAULT_WMT_CFG_NAME);

    while ((opt = getopt(argc, argv, "p:m:d:b:c:SPh")) != -1) {
        switch (opt) {
        case 'p':
            snprintf(cfg.fw_dir, sizeof(cfg.fw_dir), "%s", optarg);
            break;
        case 'm':
            if (strcasecmp(optarg, "btif") == 0) {
                cfg.stp_mode = STP_MODE_BTIF_FULL;
            } else if (strcasecmp(optarg, "sdio") == 0) {
                cfg.stp_mode = STP_MODE_SDIO;
            } else if (strcasecmp(optarg, "uart") == 0) {
                cfg.stp_mode = STP_MODE_UART_FULL;
            } else {
                fprintf(stderr, "wmt_bringup: unknown mode '%s'\n", optarg);
                return 2;
            }
            break;
        case 'd':
            snprintf(cfg.uart_dev, sizeof(cfg.uart_dev), "%s", optarg);
            break;
        case 'b':
            cfg.uart_baud = (uint32_t)strtoul(optarg, NULL, 10);
            break;
        case 'c':
            cfg.chip_id = (uint32_t)strtoul(optarg, NULL, 16);
            break;
        case 'S':
            cfg.skip_detect = 1;
            break;
        case 'P':
            cfg.power_on_probe = 0;
            break;
        case 'h':
            print_usage(argv[0]);
            return 0;
        default:
            print_usage(argv[0]);
            return 2;
        }
    }

    if (install_signal_handlers() != 0) {
        perror("sigaction");
        return 1;
    }

    /* Step 1: Equivalent of wmt_loader */
    if (!cfg.skip_detect) {
        if (run_wmt_detect_loader(&cfg) != 0) {
            return 1;
        }
    }

    /* Step 2: Open /dev/stpwmt & configure WMT driver */
    g_stpwmt_fd = open_dev_with_retry(WMT_STP_DEV, O_RDWR | O_NOCTTY, MTK_OPEN_RETRY_MAX, 200U);
    if (g_stpwmt_fd < 0) {
        fprintf(stderr, "wmt_bringup: cannot open %s (%s)\n", WMT_STP_DEV, strerror(errno));
        return 1;
    }

    if (cfg.chip_id == 0U) {
        ret = ioctl(g_stpwmt_fd, WMT_IOCTL_WMT_QUERY_CHIPID, 0);
        cfg.chip_id = (ret > 0) ? (uint32_t)ret : WMT_CHIP_ID_MT8163;
    }

    /* Tell chip ID, config file name, port name (non-fatal on patched Linux 6.1 driver) */
    (void)ioctl(g_stpwmt_fd, WMT_IOCTL_WMT_TELL_CHIPID, (unsigned long)cfg.chip_id);
    (void)ioctl(g_stpwmt_fd, WMT_IOCTL_WMT_CFG_NAME, cfg.wmt_cfg_name);
    (void)ioctl(g_stpwmt_fd, WMT_IOCTL_SET_PATCH_NAME, cfg.fw_dir);
    if (cfg.stp_mode == STP_MODE_UART_FULL || cfg.stp_mode == STP_MODE_UART_MAND) {
        const char *port_base = strrchr(cfg.uart_dev, '/');
        port_base = (port_base != NULL) ? (port_base + 1) : cfg.uart_dev;
        (void)ioctl(g_stpwmt_fd, WMT_IOCTL_PORT_NAME, (void *)port_base);
    }

    /* Pack HIF mode: bits[3:0]=stp_mode, bits[7:4]=fm_mode, bits[31:8]=uart_baud */
    hif_arg = ((cfg.uart_baud & 0x00FFFFFFU) << 8) |
              ((cfg.fm_mode & 0x0FU) << 4) |
              (cfg.stp_mode & 0x0FU);
    if (ioctl(g_stpwmt_fd, WMT_IOCTL_SET_STP_MODE, (unsigned long)hif_arg) != 0) {
        fprintf(stderr, "wmt_bringup: SET_STP_MODE(0x%08x) failed: %s\n",
                (unsigned int)hif_arg, strerror(errno));
        close(g_stpwmt_fd);
        return 1;
    }

    (void)ioctl(g_stpwmt_fd, WMT_IOCTL_WMT_COREDUMP_CTRL, (unsigned long)cfg.coredump_ctrl);
    if (ioctl(g_stpwmt_fd, WMT_IOCTL_SET_LAUNCHER_KILL, 0UL) != 0) {
        fprintf(stderr, "wmt_bringup: SET_LAUNCHER_KILL(0) failed: %s\n", strerror(errno));
        close(g_stpwmt_fd);
        return 1;
    }

    if (cfg.power_on_probe) {
        pwr_pid = spawn_pwr_on_worker(g_stpwmt_fd);
        if (pwr_pid < 0) {
            fprintf(stderr, "wmt_bringup: fork for power-on probe failed: %s\n", strerror(errno));
            close(g_stpwmt_fd);
            return 1;
        }
    } else {
        (void)write_ready_marker("/tmp/wmt.ready");
    }

    /* Step 3: Poll /dev/stpwmt & serve kernel->userspace command callbacks */
    while (!g_stop_requested) {
        struct pollfd pfd;
        char cmd[256];
        char resp[64];
        ssize_t nread;
        int cmd_rc;

        if (pwr_pid > 0) {
            int st = 0;
            if (waitpid(pwr_pid, &st, WNOHANG) == pwr_pid) {
                if (WIFEXITED(st) && WEXITSTATUS(st) == 0) {
                    (void)write_ready_marker("/tmp/wmt.ready");
                }
                pwr_pid = -1;
            }
        }

        pfd.fd = g_stpwmt_fd;
        pfd.events = POLLIN;
        pfd.revents = 0;

        ret = poll(&pfd, 1, (pwr_pid > 0) ? 200 : 2000);
        if (ret < 0) {
            if (errno == EINTR) {
                continue;
            }
            fprintf(stderr, "wmt_bringup: poll error: %s\n", strerror(errno));
            break;
        }
        if (ret == 0 || (pfd.revents & POLLIN) == 0) {
            continue;
        }

        memset(cmd, 0, sizeof(cmd));
        nread = read(g_stpwmt_fd, cmd, sizeof(cmd) - 1U);
        if (nread <= 0) {
            continue;
        }
        cmd[nread] = '\0';
        while (nread > 0 && (cmd[nread - 1] == '\n' || cmd[nread - 1] == '\r')) {
            cmd[--nread] = '\0';
        }

        cmd_rc = dispatch_stpwmt_cmd(&cfg, cmd);
        if (cmd_rc == 0) {
            snprintf(resp, sizeof(resp), "ok");
        } else if (cmd_rc == 1) {
            snprintf(resp, sizeof(resp), "cmd not found");
        } else {
            snprintf(resp, sizeof(resp), "resp_%d", cmd_rc);
        }

        if (write(g_stpwmt_fd, resp, strlen(resp)) < 0) {
            fprintf(stderr, "wmt_bringup: write('%s') failed: %s\n", resp, strerror(errno));
        }
    }

    (void)ioctl(g_stpwmt_fd, WMT_IOCTL_SET_LAUNCHER_KILL, 1UL);
    (void)cmd_close_stp(&cfg);
    if (pwr_pid > 0) {
        (void)waitpid(pwr_pid, NULL, WNOHANG);
    }
    close(g_stpwmt_fd);
    g_stpwmt_fd = -1;
    return 0;
}
