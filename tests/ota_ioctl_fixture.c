/* Host-only stand-in for the fscrypt ioctl on synthetic user directories. */
#define _GNU_SOURCE
#include <fcntl.h>
#include <linux/fscrypt.h>
#include <stdarg.h>
#include <sys/ioctl.h>
#include <unistd.h>

int __wrap_ioctl(int fd, unsigned long op, ...) {
    if (op != FS_IOC_GET_ENCRYPTION_POLICY_EX || faccessat(fd, "v2", F_OK, 0))
        return -1;
    va_list ap;
    va_start(ap, op);
    struct fscrypt_get_policy_ex_arg *arg = va_arg(ap, struct fscrypt_get_policy_ex_arg *);
    va_end(ap);
    arg->policy_size = sizeof(arg->policy.v2);
    arg->policy.v2.version = FSCRYPT_POLICY_V2;
    arg->policy.v2.contents_encryption_mode = FSCRYPT_MODE_AES_256_XTS;
    arg->policy.v2.filenames_encryption_mode = FSCRYPT_MODE_AES_256_CTS;
    return 0;
}
