#!/bin/sh
# Reviewer's re-check: for a snapshot of the repository (made by resnap.sh) generate the reference model, validate every
# descriptor against the SCA 4.1 Appendix D-1 DTD text (third-party copy, see report) and compare the generated CF IDL
# with the Appendix C IDL of the same copy. Usage: recheck.sh <snapshot dir> ; everything is written under review5/rc_<rev>/.
R=/tmp/claude-0/s/343991668916/scratchpad/review5
D=$1; T=${D##*_}; W=$R/rc_$T; rm -rf $W; mkdir -p $W; cd $W
export PYTHONPATH=$D/host
DTD=$R/ref/sca-jtnc/dtd_clean
for spec in ref_waveform:host_linux ref_waveform:host_split ref_waveform:zcu102 sca_showcase:host_linux sca_showcase:host_split; do
  m=${spec%%:*}; d=${spec##*:}; [ -d $D/examples/$m ] || continue
  cp -r $D/examples/$m/user u_${m}_$d
  (cd $D && python -m wf generate examples/$m/model.json --deployment $d --out $W/g_${m}_$d --user-dir $W/u_${m}_$d --backends native,sca,docs > $W/gen_${m}_$d.log 2>&1) || echo "GENERATE FAILED $m/$d: $(grep -v 'user code' gen_${m}_$d.log | tail -1)"
done
: > dtd41.log
for f in $(find . -path "*/gen/sca/*" -name "*.xml" | sort); do
  case "$f" in *.spd.xml) d=softpkg;; *.scd.xml) d=softwarecomponent;; *.prf.xml) d=properties;; *.sad.xml) d=softwareassembly;; *.dcd.xml) d=deviceconfiguration;; *.dmd.xml) d=domainmanagerconfiguration;; *.dpd.xml) d=devicepkg;; *.pdd.xml) d=platformdeployment;; *.add.xml) d=applicationdeployment;; *) echo "rc=? no-dtd $f" >> dtd41.log; continue;; esac
  out=$(xmllint --noout --dtdvalid $DTD/$d.4.1.dtd "$f" 2>&1); rc=$?; echo "rc=$rc $d.4.1.dtd $f" >> dtd41.log; [ $rc -ne 0 ] && echo "$out" >> dtd41.log
done
echo "descriptors valid against the 4.1 DTDs: $(grep -c '^rc=0' dtd41.log), invalid: $(grep -c '^rc=[1-9]' dtd41.log)"
for k in spd scd prf sad dcd dmd dpd pdd add; do printf "  %s: %s valid, %s invalid\n" $k "$(grep -c "^rc=0 .*\.$k\.xml" dtd41.log)" "$(grep -c "^rc=[1-9] .*\.$k\.xml" dtd41.log)"; done
G=g_ref_waveform_host_linux/gen/sca
if [ -d $G/idl ]; then
  INC=$(for d in $(find $G -name "*.idl" -exec dirname {} \; | sort -u); do printf -- "-I%s " $d; done)
  : > gen_all.idl
  for f in $(find $G -name "*.idl" | sort); do
    if $R/idlc/omniidl.sh -p $R/idlc/be -b sigdump $INC $f > /dev/null 2> idl_$(basename $f).err; then echo "#include \"$W/$f\"" >> gen_all.idl; echo "IDL compiles: $(basename $f) $(grep -c Warning idl_$(basename $f).err) warning(s)"
    else echo "IDL COMPILE FAILED $(basename $f): $(head -1 idl_$(basename $f).err | sed 's#.*/gen/sca/##')"; fi
  done
  $R/idlc/omniidl.sh -p $R/idlc/be -b sigdump $INC gen_all.idl > gen.sig 2> gen.err || echo "IDL (all files in one unit) FAILED: $(head -3 gen.err)"
  python3 $R/idlc/cmp_sig.py $R/idlc/ref41.sig gen.sig idl_compare.txt
fi
