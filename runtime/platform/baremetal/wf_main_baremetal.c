/* Process entry of the bare-metal executive.
 *
 * Host build: main(argc, argv) runs wf_main() on the one host thread; every wait inside it
 * runs the superloop. Target build: the start-up code of the BSP calls main(); there is no
 * command line, so wf_main() gets the program name only, and main() never returns. */
#include "wf/wf.h"
#include "wf/wf_osal.h"
#include "wf_bm_port.h"

#if defined(WF_BM_HOST)
int main(int argc, char **argv)
{
    if (wf_osal_init() != WF_OK) {
        return 1;
    }
    return wf_exit_code(wf_main(argc, argv));
}
#else
int main(void)
{
    static char name[] = "wf_baremetal";
    static char *argv[] = { name, 0 };
    (void)wf_osal_init();
    (void)wf_main(1, argv);
    for (;;) {
        wf_bm_port_idle(1u);    /* the waveform has ended: nothing more to run */
    }
}
#endif
