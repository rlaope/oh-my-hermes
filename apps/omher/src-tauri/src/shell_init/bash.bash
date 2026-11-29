# omher's shell integration for bash (docs/OMHER-BOUNDARY.md rule 67; src-tauri/src/shell_init.rs writes this file).
#
# omher started this bash as `bash --posix -l` with ENV naming this file. A login bash in POSIX mode reads only the
# file ENV names ("When bash is started in posix mode, as with the --posix command line option, it follows the POSIX
# standard for startup files. In this mode, interactive shells expand the ENV variable and read and execute commands
# from the file whose name is the expanded value. No other startup files are read.", bash(1), INVOCATION). So this
# file first turns POSIX mode off (which also unsets the POSIXLY_CORRECT that entering it set) and puts ENV back as it
# was, then reads the login files exactly as bash reads them for an interactive login shell ("it first reads and
# executes commands from the file /etc/profile, if that file exists. After reading that file, it looks for
# ~/.bash_profile, ~/.bash_login, and ~/.profile, in that order, and reads and executes commands from the first one
# that exists and is readable.", same section). The shell stays a login shell (`shopt login_shell`, ~/.bash_logout
# on exit). Only after them does it add the marks:
# OSC 133 A (prompt) and B (end of prompt) around PS1, C before a command runs (PS0), D with its exit code when it
# ended, and OSC 7 with the current folder. It sends no command text, reads no history, runs no program and starts
# nothing. When another integration already sends OSC 133 marks (a function or a prompt holds `]133;`), it sends none
# and only reports the folder.

builtin set +o posix
# What starting in POSIX mode leaves behind that `set +o posix` does not put back, measured against a plain `bash -l`
# (the real-pty test compares the whole state): the history file and the mail check interval bash picks when the
# environment gives none (`~/.sh_history` and 600 s instead of `~/.bash_history` and 60 s; one from the environment is
# exported and stays), and `inherit_errexit`, which POSIX mode turned on (omher starts no bash whose environment sets
# shell options, so off is the plain value). The history file is read after the startup files, so this one is.
if [[ ${HISTFILE@a} != *x* ]]; then
  HISTFILE=~/.bash_history
fi
if [[ ${MAILCHECK@a} != *x* ]]; then
  MAILCHECK=60
fi
builtin shopt -u inherit_errexit
if [ -n "${OMHER_SHELL_ENV+x}" ]; then
  builtin export ENV="$OMHER_SHELL_ENV"
  builtin unset OMHER_SHELL_ENV
else
  builtin unset ENV
fi

if [ -e /etc/profile ]; then
  . /etc/profile
fi
if [ -r ~/.bash_profile ]; then
  . ~/.bash_profile
elif [ -r ~/.bash_login ]; then
  . ~/.bash_login
elif [ -r ~/.profile ]; then
  . ~/.profile
fi

if [[ $- == *i* ]]; then
  # 1 sends the OSC 133 marks, 0 when another integration already does (a subshell reads this shell's own functions
  # once; no program runs)
  __omher_si_marks=1
  if [[ "$(builtin declare -f)${PS0-}${PS1-}${PS2-}${PROMPT_COMMAND-}" == *']133;'* ]]; then
    __omher_si_marks=0
  fi
  # a command started since the last prompt (its C was sent), so the next prompt sends its D
  __omher_si_ran=

  # OSC 7: file://<this computer>/<the folder, percent-encoded byte by byte>
  __omher_si_cwd() {
    local LC_ALL=C p="$PWD" out= c i n
    for (( i = 0; i < ${#p}; i++ )); do
      c="${p:i:1}"
      case "$c" in
        [A-Za-z0-9/._~-]) out+="$c" ;;
        *)
          builtin printf -v n '%d' "'$c"
          builtin printf -v c '%%%02X' $(( (n + 256) % 256 ))
          out+="$c"
          ;;
      esac
    done
    builtin printf '\e]7;file://%s%s\a' "$HOSTNAME" "$out"
  }

  # first in PROMPT_COMMAND, so $? is still the command's; it hands $? on unchanged
  __omher_si_precmd() {
    local ec=$?
    if [[ $__omher_si_marks == 1 && -n $__omher_si_ran ]]; then
      builtin printf '\e]133;D;%s\a' "$ec"
    fi
    __omher_si_ran=
    __omher_si_cwd
    return $ec
  }

  # last in PROMPT_COMMAND: a theme that builds PS1 again in its own hook has done so by now
  __omher_si_prompt() {
    local ec=$?
    if [[ $__omher_si_marks == 1 ]]; then
      if [[ ${PS1-} != *$'\e]133;A'* ]]; then
        PS1=$'\\[\e]133;A\a\\]'"${PS1-}"$'\\[\e]133;B\a\\]'
      fi
      # PS0 is shown after a command line is read and before it runs; the subscript sets the flag in this shell
      # and expands to nothing (only while prompt strings are expanded: `shopt promptvars`, on by default)
      if [[ ${PS0-} != *$'\e]133;C'* ]] && builtin shopt -q promptvars; then
        PS0="${PS0-}"'${__omher_si_none[__omher_si_ran=1]-}'$'\e]133;C\a'
      fi
    fi
    return $ec
  }

  PROMPT_COMMAND="__omher_si_precmd"$'\n'"${PROMPT_COMMAND-}"
  # an array of several (bash 5.1): omher's goes last as its own element; else at the end of the one string
  if [[ -n ${PROMPT_COMMAND[1]+x} ]]; then
    PROMPT_COMMAND+=(__omher_si_prompt)
  else
    PROMPT_COMMAND+=$'\n'"__omher_si_prompt"
  fi
fi
