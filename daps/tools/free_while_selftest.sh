#!/bin/bash
# self-test of free_while.sh with a stub docker. Case A: unbracketed pattern, launched via a wrapper that names
# the pattern (the old failure). Case B: bracketed pattern. Case C: TERM. Each must issue "docker start".
set -u
T=$(mktemp -d); mkdir -p $T/bin $T/x; printf '#!/bin/bash\necho "docker $*" >> %s/calls\n' $T > $T/bin/docker; chmod +x $T/bin/docker
export PATH=$T/bin:$PATH
cp "$(dirname "$0")"/free_while.sh $T/x/free_while.sh; sed -i "s#~/esj/logs/free_while-\$C.log#$T/log-\$C#" $T/x/free_while.sh
printf '#!/bin/bash\nsleep 20\n' > $T/chainA.sh; cp $T/chainA.sh $T/chainB.sh; printf '#!/bin/bash\nsleep 300\n' > $T/chainC.sh
bash $T/chainA.sh & bash $T/chainB.sh & bash $T/chainC.sh & CC=$!
sleep 1
bash -c "exec bash $T/x/free_while.sh dummyA chainA.sh" & A=$!
bash $T/x/free_while.sh dummyB "chainB.s[h]" & B=$!
bash $T/x/free_while.sh dummyC "chainC.s[h]" & C=$!
sleep 5; kill $C
t0=$(date +%s); wait $A $B $C; echo "all free_while exited after $(( $(date +%s) - t0 )) s"
kill $CC 2>/dev/null
echo "--- calls"; sort $T/calls; echo "--- logs"; cat $T/log-*
rm -rf $T
