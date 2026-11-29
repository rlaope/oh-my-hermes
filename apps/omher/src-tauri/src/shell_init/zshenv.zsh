# omher's shell integration for zsh (docs/OMHER-BOUNDARY.md rule 67; src-tauri/src/shell_init.rs writes this file).
#
# omher started this zsh with ZDOTDIR set to the folder this file is in, so zsh read this file in place of the
# person's own .zshenv ("Commands are first read from /etc/zshenv; this cannot be overridden." ... "Commands are then
# read from $ZDOTDIR/.zshenv." ... "If ZDOTDIR is unset, HOME is used instead.", zsh(1), STARTUP/SHUTDOWN FILES). It
# puts ZDOTDIR back as it was first, then reads the person's own .zshenv from there; zsh itself then reads .zprofile,
# .zshrc, .zlogin and at the end .zlogout from that ZDOTDIR (or HOME) as it always does. Only at the
# first prompt, after all of them, does it start sending the marks: OSC 133 A (prompt) and B (end of prompt) around
# PS1, C before a command runs, D with its exit code when it ended, and OSC 7 with the current folder. It sends no
# command text, reads no history, runs no program and starts nothing. When another integration already sends OSC 133
# marks (a function or the prompt holds `]133;`), it sends none and only reports the folder.

if [[ -n ${OMHER_SHELL_ZDOTDIR+x} ]]; then
  builtin export ZDOTDIR=$OMHER_SHELL_ZDOTDIR
  builtin unset OMHER_SHELL_ZDOTDIR
else
  builtin unset ZDOTDIR
fi

if [[ -o rcs && -r ${ZDOTDIR:-$HOME}/.zshenv ]]; then
  builtin source ${ZDOTDIR:-$HOME}/.zshenv
fi

if [[ -o interactive ]]; then
  # set at the first prompt: 1 sends the OSC 133 marks, 0 when another integration already does
  typeset -gi _omher_si_marks=0
  # a command started since the last prompt (its C was sent), so the next prompt sends its D
  typeset -g _omher_si_ran=

  _omher_si_boot() {
    builtin emulate -L zsh
    precmd_functions=(${precmd_functions:#_omher_si_boot})
    local f
    _omher_si_marks=1
    for f in ${(k)functions}; do
      [[ $f == _omher_si_* ]] && continue
      if [[ ${functions[$f]} == *']133;'* ]]; then
        _omher_si_marks=0
        break
      fi
    done
    [[ $PS1$RPS1$PS2 == *']133;'* ]] && _omher_si_marks=0
    precmd_functions=(_omher_si_precmd ${precmd_functions:#_omher_si_*} _omher_si_prompt)
    preexec_functions=(${preexec_functions:#_omher_si_*} _omher_si_preexec)
    _omher_si_cwd
    _omher_si_prompt
  }

  # first of the prompt hooks, so $? is still the command's
  _omher_si_precmd() {
    local ec=$?
    builtin emulate -L zsh
    if (( _omher_si_marks )) && [[ -n $_omher_si_ran ]]; then
      builtin print -rn -- $'\e]133;D;'$ec$'\a'
    fi
    _omher_si_ran=
    _omher_si_cwd
    return ec
  }

  # last of the prompt hooks: a theme that builds PS1 again in its own hook has done so by now
  _omher_si_prompt() {
    local ec=$?
    builtin emulate -L zsh
    if (( _omher_si_marks )) && [[ -o prompt_percent && $PS1 != *$'\e]133;A'* ]]; then
      PS1=$'%{\e]133;A\a%}'$PS1$'%{\e]133;B\a%}'
    fi
    return ec
  }

  _omher_si_preexec() {
    (( _omher_si_marks )) && builtin print -rn -- $'\e]133;C\a'
    _omher_si_ran=1
  }

  # OSC 7: file://<this computer>/<the folder, percent-encoded byte by byte>
  _omher_si_cwd() {
    builtin emulate -L zsh -o no_multibyte
    local p=$PWD out= c
    local -i i
    for (( i = 1; i <= $#p; i++ )); do
      c=$p[i]
      if [[ $c == [A-Za-z0-9/._~-] ]]; then
        out+=$c
      else
        builtin printf -v c '%%%02X' "'$c"
        out+=$c
      fi
    done
    builtin print -rn -- $'\e]7;file://'$HOST$out$'\a'
  }

  typeset -ga precmd_functions preexec_functions
  precmd_functions+=(_omher_si_boot)
fi
