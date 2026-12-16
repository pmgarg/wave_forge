/* Process entry for POSIX/Linux: the generated code supplies wf_main(). */
#include "wf/wf.h"

int main(int argc, char **argv)
{
    return wf_exit_code(wf_main(argc, argv));
}
