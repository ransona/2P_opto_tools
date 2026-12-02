function listener = startPhotoStimListener(localPort)
%STARTPHOTOSTIMLISTENER Localhost UDP command listener.
% Commands: PREP, ARM, STATUS, MODE, STOP. No arbitrary MATLAB evaluation.
if nargin < 1 || isempty(localPort), localPort = 5012; end
global photoStimDedicatedListener
if ~isempty(photoStimDedicatedListener)
    try photoStimDedicatedListener.stop(); catch, end
end
socket = java.net.DatagramSocket(localPort,java.net.InetAddress.getByName('127.0.0.1'));
socket.setSoTimeout(1);
timerObj = timer('ExecutionMode','fixedSpacing','Period',0.01,'BusyMode','drop', ...
    'TimerFcn',@pollSocket,'ErrorFcn',@timerError);
listener = struct('port',localPort,'socket',socket,'timer',timerObj, ...
    'stop',@stopListener,'isRunning',@()strcmp(timerObj.Running,'on'));
photoStimDedicatedListener = listener;
fprintf('PhotoStim UDP listener listening on localhost:%d\n',localPort);
fprintf('Commands: PREP, ARM, STATUS, MODE IMAGING|STIMULATION, STOP\n');
start(timerObj);

    function pollSocket(~,~)
        for k=1:32
            bytes=zeros(4096,1,'uint8');
            packet=java.net.DatagramPacket(bytes,numel(bytes));
            try socket.receive(packet); catch ME
                if ~contains(lower(char(ME.message)),'timed out'), warning('PhotoStimListener:Receive','%s',ME.message); end
                return;
            end
            data=typecast(packet.getData(),'uint8');
            data=data(1:packet.getLength());
            reply=execute(strtrim(native2unicode(data(:)','UTF-8')));
            out=unicode2native(reply,'UTF-8');
            socket.send(java.net.DatagramPacket(out,numel(out),packet.getAddress(),packet.getPort()));
        end
    end
    function reply=execute(command)
        try
            value = [];
            parts = strsplit(strtrim(command));
            cmd = upper(parts{1});
            argument = '';
            if numel(parts) > 1, argument = strtrim(parts{2}); end
            switch cmd
                case 'PREP'
                    durationS = str2double(argument);
                    if ~isfinite(durationS) || durationS <= 0
                        error('PREP syntax is: PREP <durationSeconds>.');
                    end
                    options=struct();
                    if numel(parts) >= 3, options.pattern=lower(strtrim(parts{3})); end
                    if numel(parts) >= 4, options.everyNthVolume=str2double(parts{4}); end
                    value=photoStimPrep(durationS,options);
                case 'ARM', value=photoStimArm();
                case 'STATUS', value=photoStimStatus();
                case 'MODE'
                    if numel(parts) < 2 || ~ismember(upper(argument),{'IMAGING','STIMULATION'})
                        error('MODE syntax is: MODE IMAGING or MODE STIMULATION.');
                    end
                    value=photoStimSetOutputMode(lower(argument));
                case 'STOP', value=photoStimStop();
                otherwise, reply=['ERROR unknown command: ' command]; return;
            end
            reply=['OK ' evalc('disp(value)')];
        catch ME
            reply=['ERROR ' ME.message];
        end
    end
    function stopListener()
        try stop(timerObj); catch, end
        try delete(timerObj); catch, end
        try socket.close(); catch, end
        photoStimDedicatedListener=[];
        fprintf('PhotoStim UDP listener stopped.\n');
    end
    function timerError(~,event)
        warning('PhotoStimListener:Timer','%s',event.Data.Message);
    end
end
